'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { PassThrough } = require('node:stream');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const http = require('node:http');
const vm = require('node:vm');
const { launchConfig, sameOrigin, pageAllowed, popupKind, requestAllowed, downloadAllowed, HEADER, windowBounds } = require('../host-policy.cjs');
const { startBackend, verifyHealth } = require('../backend.cjs');

const origin = 'http://127.0.0.1:54321';

test('initial window and minimum sizes fit a small logical work area without double DPI scaling', () => {
  for (const area of [{x:0,y:0,width:1920,height:1040}, {x:0,y:0,width:960,height:500},
    {x:-1280,y:24,width:1280,height:696}]) {
    const bounds = windowBounds(area);
    assert.ok(bounds.width <= area.width && bounds.height <= area.height);
    assert.ok(bounds.minWidth <= bounds.width && bounds.minHeight <= bounds.height);
    assert.ok(bounds.x >= area.x && bounds.x + bounds.width <= area.x + area.width);
    assert.ok(bounds.y >= area.y && bounds.y + bounds.height <= area.y + area.height);
  }
  assert.deepEqual(windowBounds({x:0,y:0,width:960,height:500}),
    {x:0,y:0,width:960,height:500,minWidth:960,minHeight:500});
});

test('existing bounds fit the approved minimum and current work area', () => {
  const area = { x: -1280, y: 24, width: 1280, height: 696 };
  assert.deepEqual(windowBounds(area, { x: -1200, y: 60, width: 1100, height: 650 }),
    { x: -1280, y: 24, width: 1280, height: 696, minWidth: 1280, minHeight: 696 });
  assert.deepEqual(windowBounds({ x: 1920, y: 20, width: 960, height: 500 },
    { x: 2100, y: 100, width: 1200, height: 760 }),
  { x: 1920, y: 20, width: 960, height: 500, minWidth: 960, minHeight: 500 });
});

test('host denies remote/credential origins, documents and arbitrary popups', () => {
  assert.equal(sameOrigin(`${origin}/api`, origin), true);
  for (const url of ['http://127.0.0.1:54322/', 'http://localhost:54321/', 'file:///etc/passwd', 'https://example.com', 'http://name:pass@127.0.0.1:54321/', 'javascript:alert(1)']) {
    assert.equal(sameOrigin(url, origin), false, url);
    assert.equal(pageAllowed(url, origin), false, url);
    assert.equal(popupKind(url, origin), 'deny', url);
  }
  assert.equal(pageAllowed(`${origin}/workspace/?case_id=2`, origin), true);
  assert.equal(pageAllowed(`${origin}/static/app.js`, origin), false);
  assert.equal(popupKind(`${origin}/analysis?case_id=2`, origin), 'page');
  assert.equal(popupKind(`${origin}/api/export/tracked.xlsx?case_id=2`, origin), 'download');
  assert.equal(popupKind(`${origin}/api/account-ids/template`, origin), 'download');
  assert.equal(popupKind(`${origin}/api/cases/2/export`, origin), 'download');
  assert.equal(popupKind(`${origin}/api/cases/2/export/extra`, origin), 'deny');
  assert.equal(popupKind(`${origin}/api/cases/0/export`, origin), 'deny');
  assert.equal(popupKind(`${origin}/api/cases`, origin), 'deny');
});

test('requests require an owned renderer and exact backend origin; blob downloads stay local', () => {
  const owned = new Set([7]);
  assert.equal(requestAllowed(`${origin}/static/graph-layout.js`, origin, 7, owned), true);
  for (const id of [-1, 0, 8, undefined]) assert.equal(requestAllowed(`${origin}/`, origin, id, owned), false);
  assert.equal(requestAllowed('https://example.com/', origin, 7, owned), false);
  assert.equal(downloadAllowed(`blob:${origin}/a-b`, origin), true);
  assert.equal(downloadAllowed('blob:https://example.com/a', origin), false);
});

test('no launch configuration names an official review grant for the backend', t => {
  // Review grants such as the source-image review reach the backend only from a
  // private Mac source trial's own bootstrap, never from this host.
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-launch-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const python = path.join(directory, 'python'); fs.writeFileSync(python, 'not executed');
  const scope = path.join(directory, 'scope.json');
  const trialData = path.join(directory, 'funds-trace-model-trial-local', 'data');
  const grants = ['Balance', 'Counterparty', 'Trace', 'Pair', 'PdfCell', 'Direction', 'Subaccount', 'Residence', 'OpeningReply'];
  const env = { FUNDS_TRACE_MODEL_ENDPOINTS: '{}', FUNDS_TRACE_REFERENCE_REVIEW_SCOPE_FILE: scope,
    ...Object.fromEntries(grants.map(name => [`FUNDS_TRACE_OFFICIAL_${name.toUpperCase()}_REVIEW_FILE`, scope])) };
  const configs = [
    launchConfig({ packaged: false, repoRoot: directory, python, dataDir: path.join(directory, 'data'), env }),
    launchConfig({ packaged: false, repoRoot: directory, python, dataDir: directory, synthetic: true, env }),
    launchConfig({ packaged: false, platform: 'darwin', repoRoot: directory, python, dataDir: trialData, modelTrial: true, env }),
  ];
  for (const config of configs) {
    assert.deepEqual(Object.keys(config).filter(key => /^official.*ReviewFile$/.test(key)), []);
    assert.deepEqual(Object.keys(config.env).filter(key => /official/i.test(key)), []);
  }
  assert.equal(configs[2].referenceReviewScopeFile, scope);
});

test('source launch isolates runtime and Python settings, preserving only normal license configuration', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-launch-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const python = path.join(directory, 'python'); fs.writeFileSync(python, 'not executed');
  const env = { PATH: 'preserved', FUND_DATA_DIR: '/unrelated/data', PYTHONPATH: '/injected', FUNDS_TRACE_PYTHON: '/wrong/python', FUNDS_TRACE_LICENSE_SECRET: 'test-only-value', FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE: path.join(directory, 'public.pem') };
  const normal = launchConfig({ packaged: false, repoRoot: directory, python, dataDir: path.join(directory, 'data'), env });
  assert.equal(normal.command, python);
  assert.deepEqual(normal.args, [path.join(directory, 'desktop_backend.py')]);
  assert.equal(normal.env.FUND_DATA_DIR, undefined);
  assert.equal(normal.env.PYTHONPATH, undefined);
  assert.equal(normal.env.FUNDS_TRACE_PYTHON, undefined);
  assert.equal(normal.env.FUNDS_TRACE_LICENSE_SECRET, 'test-only-value');
  assert.equal(normal.env.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE, env.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE);
  assert.equal(normal.env.PYTHONUTF8, '1');
  assert.equal(launchConfig({ packaged: false, repoRoot: directory, python, dataDir: directory, synthetic: true, env }).env.FUNDS_TRACE_LICENSE_SECRET, undefined);
  assert.equal(launchConfig({ packaged: false, repoRoot: directory, python, dataDir: directory, synthetic: true, env }).env.FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE, undefined);
  assert.throws(() => launchConfig({ packaged: false, repoRoot: directory, python, dataDir: directory, env: { FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE: 'relative.pem' } }), /absolute/);
  assert.throws(() => launchConfig({ packaged: false, repoRoot: directory, python: 'python', dataDir: directory }), /absolute/);
});

test('the choice between the Rust and the Python code reaches the backend, any other value does not', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-native-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const python = path.join(directory, 'python'); fs.writeFileSync(python, 'not executed');
  const passed = value => launchConfig({ packaged: false, repoRoot: directory, python, dataDir: path.join(directory, 'data'),
    env: value === undefined ? {} : { FUNDS_TRACE_NATIVE: value } }).env.FUNDS_TRACE_NATIVE;
  assert.deepEqual(['0', '1', 'yes', '', undefined].map(passed), ['0', '1', undefined, undefined, undefined]);
});

test('only an isolated source launch passes trial model and PDF configuration', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-model-trial-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const python = path.join(directory, 'python'); fs.writeFileSync(python, 'not executed');
  const mineru = path.join(directory, 'mineru-kit'), models = path.join(directory, 'models');
  const env = { FUNDS_TRACE_MODEL_ENDPOINTS: '{}', FUNDS_TRACE_LICENSE_SECRET: 'test-only-value',
    FUND_MINERU_EXECUTABLE: mineru, FUND_MINERU_MODEL_DIR: models };
  const config = { packaged: false, repoRoot: directory, python, dataDir: path.join(directory, 'data'), env };
  const timeoutKey = 'FUND_MINERU_REVIEW_TIMEOUT_SECONDS';
  const normal = launchConfig(config);
  assert.equal('modelTrial' in normal, false);
  assert.equal(normal.env.FUND_MINERU_EXECUTABLE, undefined);
  assert.equal(normal.env.FUND_MINERU_MODEL_DIR, undefined);
  const trial = launchConfig({ ...config, modelTrial: true });
  assert.equal(trial.modelTrial, '{}');
  assert.equal(trial.env.FUNDS_TRACE_MODEL_ENDPOINTS, undefined);
  assert.equal(trial.env.FUNDS_TRACE_LICENSE_SECRET, undefined);
  assert.equal(trial.env.FUND_MINERU_EXECUTABLE, mineru);
  assert.equal(trial.env.FUND_MINERU_MODEL_DIR, models);
  assert.equal(trial.env[timeoutKey], undefined);
  for (const value of ['90', '600', '900']) {
    const configured = { ...config, env: { ...env, [timeoutKey]: value } };
    assert.equal(launchConfig(configured).env[timeoutKey], undefined);
    assert.equal(launchConfig({ ...configured, modelTrial: true }).env[timeoutKey], value);
  }
  for (const value of ['', '89', '901', '090', '90.0', '9e1', '90\n', '９０', ' 90', 90]) {
    assert.throws(() => launchConfig({ ...config, modelTrial: true,
      env: { ...env, [timeoutKey]: value } }), /90 to 900/);
  }
  assert.throws(() => launchConfig({ ...config, modelTrial: true,
    env: { [timeoutKey]: '600' } }), /absolute paths/);
  assert.throws(() => launchConfig({ ...config, modelTrial: true,
    env: { FUND_MINERU_EXECUTABLE: mineru } }), /absolute paths/);
  assert.throws(() => launchConfig({ ...config, modelTrial: true,
    env: { ...env, FUND_MINERU_MODEL_DIR: 'relative' } }), /absolute paths/);
  assert.throws(() => launchConfig({ ...config, modelTrial: true, packaged: true }), /isolated source profile/);
  assert.throws(() => launchConfig({ ...config, modelTrial: true, dataDir: directory }), /isolated source profile/);
});

test('reference scope path travels through private bootstrap config only in a Mac source trial', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-model-trial-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const python = path.join(directory, 'python'); fs.writeFileSync(python, 'not executed');
  const scopeFile = path.join(directory, 'reference-scope.json');
  const key = 'FUNDS_TRACE_REFERENCE_REVIEW_SCOPE_FILE';
  const env = { [key]: scopeFile, FUNDS_TRACE_MODEL_ENDPOINTS: '{}' };
  const inputs = { packaged: false, platform: 'darwin', repoRoot: directory, python,
    dataDir: path.join(directory, 'data'), env };
  assert.equal(launchConfig(inputs).referenceReviewScopeFile, undefined);
  const trial = launchConfig({ ...inputs, modelTrial: true });
  assert.equal(trial.referenceReviewScopeFile, scopeFile);
  assert.equal(trial.env[key], undefined);
  assert.throws(() => launchConfig({ ...inputs, platform: 'win32', modelTrial: true }), /private Mac model trial/);
  assert.throws(() => launchConfig({ ...inputs, modelTrial: true, env: { [key]: scopeFile } }), /private Mac model trial/);
  assert.throws(() => launchConfig({ ...inputs, modelTrial: true, env: { ...env, [key]: 'relative.json' } }), /private Mac model trial/);
});

test('installed launch refuses missing/mismatched native bundles and synthetic mode without fallback', t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'funds-trace-bundle-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const backend = path.join(directory, 'backend'); fs.mkdirSync(backend);
  const input = { packaged: true, resourcesPath: directory, dataDir: path.join(directory, 'data'), platform: 'win32', arch: 'x64' };
  assert.throws(() => launchConfig(input));
  fs.writeFileSync(path.join(backend, 'build-manifest.json'), JSON.stringify({ protocol: 1, platform: 'darwin', arch: 'x64' }));
  assert.throws(() => launchConfig(input), /mismatch/);
  fs.writeFileSync(path.join(backend, 'build-manifest.json'), JSON.stringify({ protocol: 1, platform: 'win32', arch: 'x64' }));
  assert.throws(() => launchConfig(input));
  fs.writeFileSync(path.join(backend, 'funds-trace-backend.exe'), 'not executed');
  assert.equal(launchConfig(input).command, path.join(backend, 'funds-trace-backend.exe'));
  const configured = launchConfig({ ...input, env: { FUND_MINERU_REVIEW_TIMEOUT_SECONDS: '600' } });
  assert.equal(configured.env.FUND_MINERU_REVIEW_TIMEOUT_SECONDS, undefined);
  assert.throws(() => launchConfig({ ...input, synthetic: true }), /Synthetic/);
});

function fakeChild() {
  const child = new EventEmitter(); child.stdin = new PassThrough(); child.stdout = new PassThrough(); child.stderr = new PassThrough();
  child.kills = [];
  child.kill = signal => { child.kills.push(signal || 'SIGTERM'); queueMicrotask(() => child.emit('exit', null, signal)); };
  return child;
}
const config = { command: '/explicit/python', args: ['/explicit/desktop_backend.py'], cwd: '/explicit', env: {}, dataDir: '/explicit/data', synthetic: true };

test('backend bootstrap sends token only over stdin, requires health, EOF stop is idempotent', async () => {
  const child = fakeChild(); let options, command, args, input = '', healthCalls = 0;
  child.stdin.on('data', value => { input += value; });
  child.stdin.on('finish', () => queueMicrotask(() => child.emit('exit', 0)));
  // Review grants never travel from this host, even when a configuration carries them.
  const granted = { ...config, officialPdfCellReviewFile: '/explicit/cell.json', officialBalanceReviewFile: '/explicit/balance.json' };
  const instance = startBackend(granted, { spawnProcess: (cmd, argv, opts) => { command = cmd; args = argv; options = opts; return child; }, health: async (port, token) => { healthCalls++; assert.equal(port, 54321); assert.match(token, /^[a-f0-9]{64}$/); }, readyTimeout: 1000 });
  const bootstrap = JSON.parse(input); assert.equal(bootstrap.protocol, 1); assert.equal(bootstrap.synthetic, true); assert.equal(bootstrap.dataDir, config.dataDir);
  assert.deepEqual(Object.keys(bootstrap).filter(key => /^official.*ReviewFile$/.test(key)), []);
  assert.equal(input.includes('/explicit/cell.json') || input.includes('/explicit/balance.json'), false);
  assert.equal(command, config.command); assert.deepEqual(args, config.args);
  assert.equal(options.shell, false); assert.equal(options.windowsHide, true);
  assert.equal(JSON.stringify(options).includes(bootstrap.token), false);
  child.stdout.write('{"protocol":1,'); child.stdout.write('"port":54321}\n');
  const result = await instance.ready; assert.equal(result.origin, origin); assert.equal(healthCalls, 1);
  assert.equal(result.token, bootstrap.token);
  assert.deepEqual(await Promise.all([instance.stop(), instance.stop()]), [true, true]); assert.deepEqual(child.kills, []);
});

test('malformed, oversized and wrong-service readiness fail without exposing child output', async () => {
  for (const output of ['not readiness secret\n', '{"protocol":1,"port":0}\n', '{"protocol":1,"port":54321,"token":"secret"}\n', 'x'.repeat(5000)]) {
    const child = fakeChild(); child.stdin.on('finish', () => child.emit('exit', 0));
    const instance = startBackend(config, { spawnProcess: () => child, readyTimeout: 1000 });
    child.stdout.write(output);
    await assert.rejects(instance.ready, error => !error.message.includes('secret') && error.message.includes('readiness'));
    await instance.stop();
  }
  const child = fakeChild(); child.stdin.on('finish', () => child.emit('exit', 0));
  const instance = startBackend(config, { spawnProcess: () => child, health: async () => { throw new Error('sensitive diagnostic'); }, readyTimeout: 1000 });
  child.stdout.write('{"protocol":1,"port":54321}\n');
  await assert.rejects(instance.ready, /identity check failed/); await instance.stop();
});

test('backend timeout and kill fallback affect only the held child', async () => {
  const child = fakeChild();
  const instance = startBackend(config, { spawnProcess: () => child, readyTimeout: 10, stopTimeout: 10 });
  await assert.rejects(instance.ready, /timed out/); assert.equal(await instance.stop(), false); assert.deepEqual(child.kills, ['SIGTERM']);
});

test('starting reports extend the stall timer within the total startup limit', async () => {
  const child = fakeChild(); child.stdin.on('finish', () => child.emit('exit', 0));
  let starting = 0;
  const instance = startBackend(config, { spawnProcess: () => child, health: async () => {}, readyTimeout: 60, startupLimit: 2000,
    onStarting: () => { starting++; throw new Error('a display failure never affects startup'); } });
  // Five reports 40 ms apart outlast the 60 ms stall timer; one chunk may carry two lines.
  for (let n = 0; n < 5; n++) { await new Promise(resolve => setTimeout(resolve, 40)); child.stdout.write('{"protocol":1,"starting":true}\n'); }
  child.stdout.write('{"protocol":1,"starting":true}\n{"protocol":1,"port":54321}\n');
  assert.equal((await instance.ready).origin, origin);
  assert.equal(starting, 6, 'each starting report reaches the startup curtain');
  await instance.stop();
});

test('silence, the total limit and malformed reports still fail startup', async () => {
  for (const [options, writes, pattern] of [
    [{ readyTimeout: 30, startupLimit: 5000 }, [], /timed out/],
    [{ readyTimeout: 60, startupLimit: 120 }, Array(8).fill('{"protocol":1,"starting":true}\n'), /timed out/],
    [{ readyTimeout: 1000 }, ['{"protocol":1,"starting":"yes"}\n'], /readiness/],
    [{ readyTimeout: 1000 }, ['{"protocol":1,"starting":true,"cases":3}\n'], /readiness/],
    [{ readyTimeout: 1000 }, ['{"protocol":2,"starting":true}\n'], /readiness/],
    [{ readyTimeout: 1000 }, ['{"protocol":1,"port":54321}\n{"protocol":1,"starting":true}\n'], /readiness/],
    [{ readyTimeout: 1000 }, ['{"protocol":1,"starting":true}\n' + 'x'.repeat(5000)], /readiness/],
    [{ readyTimeout: 1000 }, ['{"protocol":1,"starting":true' + ' '.repeat(5000) + '}\n'], /readiness/],
    [{ readyTimeout: 1000 }, ['{"protocol":1,"port":54321' + ' '.repeat(5000) + '}\n'], /readiness/],
    [{ readyTimeout: 1000 }, ['null\n'], /readiness/],
  ]) {
    const child = fakeChild(); child.stdin.on('finish', () => child.emit('exit', 0));
    const instance = startBackend(config, { spawnProcess: () => child, health: () => new Promise(() => {}), ...options });
    const rejected = assert.rejects(instance.ready, pattern);
    for (const text of writes) { child.stdout.write(text); await new Promise(resolve => setTimeout(resolve, 20)); }
    await rejected;
    await instance.stop();
  }
});

test('output after the readiness line fails while the identity check runs', async () => {
  const child = fakeChild(); child.stdin.on('finish', () => child.emit('exit', 0));
  let release; const pending = new Promise(resolve => { release = resolve; });
  const instance = startBackend(config, { spawnProcess: () => child, health: () => pending, readyTimeout: 1000 });
  const rejected = assert.rejects(instance.ready, /readiness/);
  child.stdout.write('{"protocol":1,"port":54321}\n');
  child.stdout.write('{"protocol":1,"starting":true}\n');
  await rejected; release(); await instance.stop();
});

test('health checks status, protocol and exact service using main-only authorization', async t => {
  let response = { protocol: 1, service: 'FundsTrace', ready: true }, observed;
  const server = http.createServer((req, res) => { observed = req.headers[HEADER.toLowerCase()]; res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify(response)); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  await verifyHealth(server.address().port, 'test-main-only-token'); assert.equal(observed, 'test-main-only-token');
  response = { protocol: 1, service: 'Other', ready: true };
  await assert.rejects(verifyHealth(server.address().port, 'test-main-only-token'), /identity check failed/);
});

test('distribution manifest prevents cross-platform packaging and includes host source and licenses', async t => {
  const builder = require('../electron-builder.cjs');
  assert.equal(builder.appId, 'com.eysn.fundstrace');
  assert.deepEqual(builder.files, ['package.json', 'main.cjs', 'backend.cjs', 'host-policy.cjs', 'preferences.cjs', 'preload.cjs', 'updates.cjs', 'startup.cjs', 'window-shell.cjs', 'appearance.cjs', 'source-copies.cjs', 'file-transfer.cjs', 'transfer-profile.cjs', 'zstd-worker.cjs', 'zstd-encoder.wasm', 'models.cjs', 'model-manifest.json', 'runtime-unpack.cjs',
    'titlebar/index.html', 'titlebar/style.css', 'titlebar/renderer.js', 'titlebar/preload.cjs',
    'startup/index.html', 'startup/style.css', 'startup/renderer.js', 'startup/preload.cjs', 'assets/icon.png', 'assets/icon.ico',
    { from: path.resolve(__dirname, '../..'), to: '.', filter: ['LICENSE'] }]);
  const manifest = require('../package.json');
  const lock = require('../package-lock.json');
  assert.equal(manifest.license, 'SEE LICENSE IN LICENSE');
  assert.equal(lock.packages[''].license, manifest.license);
  assert.ok(fs.readFileSync(path.join(builder.files.at(-1).from, 'LICENSE'), 'utf8').includes('循迹 FundsTrace'));
  assert.deepEqual(builder.publish, { provider: 'generic', url: 'https://analytix.top/fundstrace/' });
  assert.equal(builder.nsis.deleteAppDataOnUninstall, false);
  assert.equal(builder.win.signExecutable, false);
  assert.notEqual(builder.win.signAndEditExecutable, false, 'unsigned packaging must retain executable version resources');
  // Windows only: the pinned llama.cpp server for the local review models, checked file by file after packing.
  // and the knowledge base's engine, checked against its receipt and the engine build's digest.
  assert.deepEqual(builder.win.extraResources, [{ from: path.resolve(__dirname, '../../build/desktop/llama'), to: 'llama', filter: ['**/*'] },
    { from: path.resolve(__dirname, '../../build/desktop/knowledge-engine'), to: 'knowledge-engine', filter: ['**/*'] }]);
  assert.deepEqual(builder.extraResources.slice(0, 2), [
    { from: path.resolve(__dirname, '../../build/desktop/backend/funds-trace-backend'), to: 'backend', filter: ['**/*'] },
    { from: path.resolve(__dirname, '../licenses/Apache-2.0.txt'), to: 'licenses/Analytix-Apache-2.0.txt' }
  ]);
  // The Agent panel's Harness sits beside app.asar in the layout Main reads (main.cjs runtimePaths).
  assert.deepEqual(builder.extraResources.slice(2).map(item => [path.relative(path.resolve(__dirname, '../..'), item.from).split(path.sep).join('/'), item.to]), [
    ['build/desktop/harness/node', 'harness-node'],
    ['desktop/harness', 'harness-adapter'], ['docs/prototypes/agent-workbench', 'harness-adapter/ui'],
    ['desktop/licenses/agent-workbench-NOTICES.txt', 'licenses/agent-workbench-NOTICES.txt'],
    ['desktop/licenses/agent-workbench-bundled-NOTICES.txt', 'licenses/agent-workbench-bundled-NOTICES.txt']]);
  const adapter = builder.extraResources[3].filter;
  for (const kept of ['workbench/**', 'policy/**', 'knowledge/**', 'runtime/verify.cjs', 'runtime/reviewed.json']) assert.ok(adapter.includes(kept), kept);
  for (const left of ['!tests/**', '!**/node_modules/**']) assert.ok(adapter.includes(left), left);
  // Other platforms: the stage (harness-runtime) is copied by afterPack (electron-builder skips node_modules) and read in full there; Windows ships it as an archive (runtime-unpack.cjs). Another platform's pack is refused (receipts are per target).
  await assert.rejects(builder.afterPack({ electronPlatformName: process.platform === 'win32' ? 'darwin' : 'win32', appOutDir: '/nonexistent',
    packager: { getResourcesDir: dir => path.join(dir, 'resources') } }), /its own platform/);
  // Missing native backend must fail rather than create an Electron-only package.
  if (!fs.existsSync(path.join(builder.extraResources[0].from, 'build-manifest.json'))) {
    await assert.rejects(builder.beforePack({ electronPlatformName: 'win32', arch: 1 }));
  }
});

test('both application asars enumerate only the single bilingual root license at their top level', async t => {
  const { getFileMatchers } = require('app-builder-lib/out/fileMatcher');
  const { computeFileSets, getDestinationPath } = require('app-builder-lib/out/util/appFileCopier');
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'fundstrace-license-enumeration-'));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  const names = ['LICENSE'];
  const sources = names.map(name => path.resolve(__dirname, '../..', name));
  for (const [name, builder] of [
    ['desktop', require('../electron-builder.cjs')],
    ['issuer', require('../issuer/electron-builder.cjs')],
  ]) {
    const licenseFileSet = builder.files.find(file => typeof file === 'object');
    const destination = path.join(directory, name, 'app.asar');
    const matchers = getFileMatchers({ files: [licenseFileSet] }, 'files', destination, {
      defaultSrc: path.resolve(__dirname, '..'), macroExpander: value => value,
      customBuildOptions: {}, globalOutDir: directory,
    });
    const fileSets = await computeFileSets(matchers, () => null,
      { info: { areNodeModulesHandledExternally: true } }, false);
    assert.deepEqual(fileSets.flatMap(fileSet => fileSet.files).sort(), sources, name);
    assert.deepEqual(fileSets.flatMap(fileSet => fileSet.files.map(file => getDestinationPath(file, fileSet))).sort(),
      names.map(filename => path.join(destination, filename)), name);
  }
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

// Exercise the real Main entry and Electron lifecycle events without a business server.
function mainHarness({ mkdir = async () => {}, synthetic = false, totalMemory = os.totalmem(), updater, stopBackend = async () => true, restartResponse = 0, platform = 'win32', workbenchReady = true, completeStartup = true, navigationPending = false, preferenceValues = new Map(), initialDisplay, env = {}, runtimeUnpack, recovery = false } = {}) {
  const app = new EventEmitter();
  const state = { startupTimes: [], windows: [], businessViews: [], startupViews: [], sessions: [], titlebarSessions: [], menuPopups: [], applicationMenus: [], timers: [], errors: [], backendStarts: 0, backendStops: 0, quitCount: 0, removed: [] };
  const ready = deferred();
  const nativeTheme = new EventEmitter(); nativeTheme.shouldUseDarkColors = false;
  const screen = new EventEmitter();
  let nextContentsId = 0;
  state.display = initialDisplay || { id: 1, workArea: { x: 0, y: 0, width: 1920, height: 1040 } };
  screen.getPrimaryDisplay = screen.getDisplayMatching = () => state.display;
  app.isPackaged = !!updater;
  app.getVersion = () => '0.1.7';
  app.setName = app.setAppUserModelId = () => {};
  if (platform === 'darwin') app.dock = { setIcon: icon => { state.dockIcon = icon; } };
  app.requestSingleInstanceLock = () => true;
  app.whenReady = () => Promise.resolve();
  app.getPath = () => path.join(os.tmpdir(), 'FundsTrace synthetic user');
  app.quit = () => {
    let prevented = false;
    app.emit('before-quit', { preventDefault: () => { prevented = true; } });
    if (!prevented) state.quitCount++;
  };
  function focusWindow(win) {
    for (const candidate of state.windows) candidate.hasFocus = candidate === win;
  }
  function contentsFor(owner, kind) {
    const contents = new EventEmitter(); contents.id = ++nextContentsId;
    contents.mainFrame = { url: 'about:blank' }; contents.zoomLevel = 0; contents.focusCount = 0;
    owner.loads = []; owner.fileLoads = []; owner.messages = []; owner.downloads = [];
    contents.isDestroyed = () => !!owner.destroyed;
    contents.close = options => { owner.closeOptions = options; owner.destroyed = true; };
    contents.setWindowOpenHandler = handler => { owner.popup = handler; };
    contents.getURL = () => contents.mainFrame.url;
    contents.focus = () => {
      contents.focusCount++;
      const win = kind === 'titlebar' ? owner : owner.window;
      if (win) focusWindow(win);
    };
    contents.getZoomLevel = () => contents.zoomLevel;
    contents.setZoomLevel = level => { contents.zoomLevel = level; };
    contents.reload = () => { owner.reloadCount = (owner.reloadCount || 0) + 1; };
    owner.scripts = [];
    contents.executeJavaScript = async command => { owner.scripts.push(command); return owner.canNavigate === true; };
    contents.downloadURL = url => owner.downloads.push(url);
    contents.loadFile = async filename => {
      owner.file = filename; owner.fileLoads.push(filename);
      contents.mainFrame = { url: require('node:url').pathToFileURL(filename).href };
      contents.emit('did-finish-load');
      if (kind === 'titlebar') owner.emit('ready-to-show');
    };
    contents.loadURL = async url => {
      owner.loads.push(url); contents.mainFrame = { url };
      if (kind === 'business' && workbenchReady) electron.ipcMain.emit('funds-trace:workbench', { sender: contents, senderFrame: contents.mainFrame }, 'ready');
      if (kind === 'business' && navigationPending) await new Promise(() => {});
    };
    contents.send = (channel, value) => {
      owner.messages.push({ channel, value });
      if (kind === 'startup' && completeStartup && channel === 'funds-trace:startup' && value === 'ready') queueMicrotask(() => electron.ipcMain.emit(channel,
        { sender: contents, senderFrame: contents.mainFrame }, 'complete'));
    };
    return contents;
  }
  class Window extends EventEmitter {
    constructor(options) {
      super(); this.options = options; this.shown = 0; this.focused = 0; this.hasFocus = false;
      this.bounds = { x: options.x, y: options.y, width: options.width, height: options.height };
      this.minimum = [options.minWidth, options.minHeight]; this.boundsChanges = [];
      this.contentView = new EventEmitter(); this.contentView.children = [];
      this.contentView.addChildView = view => {
        this.contentView.children.push(view); view.window = this;
        if (view.kind === 'business') this.businessView = view;
      };
      this.contentView.removeChildView = view => { this.contentView.children = this.contentView.children.filter(child => child !== view); };
      this.webContents = contentsFor(this, 'titlebar');
      state.windows.push(this);
    }
    setMenu(menu) { this.menu = menu; }
    setBackgroundColor(color) { this.backgroundColor = color; }
    setTitleBarOverlay(value) { this.overlay = value; }
    setWindowButtonVisibility(value) { this.windowButtonVisibility = value; }
    show() { this.shown++; focusWindow(this); }
    focus() { this.focused++; focusWindow(this); }
    isFocused() { return !this.destroyed && this.hasFocus; }
    isMinimized() { return true; }
    restore() { this.restored = true; }
    isDestroyed() { return Boolean(this.destroyed); }
    getBounds() { return { ...this.bounds }; }
    getContentBounds() { return { ...this.bounds, height: this.bounds.height - 60 }; }
    getMinimumSize() { return [...this.minimum]; }
    setMinimumSize(width, height) { this.minimum = [width, height]; }
    setBounds(bounds) {
      assert.ok(bounds.width >= this.minimum[0] && bounds.height >= this.minimum[1], 'minimum must be lowered before fitting bounds');
      this.bounds = { ...bounds }; this.boundsChanges.push(bounds); this.emit('move'); this.emit('resize');
    }
    maximize() { this.maximized = true; this.emit('maximize'); }
    isMaximized() { return Boolean(this.maximized); }
    isFullScreen() { return Boolean(this.fullscreen); }
    setFullScreen(value) { this.fullscreen = value; }
    close() {
      this.emit('close'); this.destroyed = true; this.hasFocus = false; this.emit('closed');
      // Electron drains the native `closed` callback's microtasks before it
      // removes the window and emits `window-all-closed`. A turn boundary keeps
      // the mock from hiding startup promise rejections inside that interval.
      if (state.windows.every(win => win.destroyed)) setImmediate(() => {
        if (state.windows.every(win => win.destroyed)) app.emit('window-all-closed');
      });
    }
  }
  class StartView {
    constructor(options) {
      this.options = options;
      this.kind = options.webPreferences.preload === path.resolve(__dirname, '../startup/preload.cjs') ? 'startup' : 'business';
      assert.equal(options.webPreferences.preload, path.resolve(__dirname, this.kind === 'startup' ? '../startup/preload.cjs' : '../preload.cjs'));
      this.webContents = contentsFor(this, this.kind);
      state[this.kind === 'startup' ? 'startupViews' : 'businessViews'].push(this);
    }
    setBackgroundColor(value) { this.backgroundColor = value; }
    setBounds(value) { this.bounds = value; }
  }
  const fromPartition = name => {
    const localSession = new EventEmitter(); localSession.partition = name; state.sessions.push(localSession);
    const prefix = name.startsWith('funds-trace-startup-') ? 'startup' : name.startsWith('funds-trace-titlebar-') ? 'titlebar' : '';
    if (prefix === 'titlebar') state.titlebarSessions.push(localSession);
    localSession.setPermissionRequestHandler = handler => { localSession.permission = handler; state[prefix ? `${prefix}Permission` : 'permission'] = handler; };
    localSession.setPermissionCheckHandler = handler => { localSession.permissionCheck = handler; state[prefix ? `${prefix}PermissionCheck` : 'permissionCheck'] = handler; };
    localSession.setDisplayMediaRequestHandler = handler => { localSession.displayMedia = handler; };
    localSession.webRequest = {
      onBeforeRequest: handler => { localSession.request = handler; state[prefix ? `${prefix}Request` : 'request'] = handler; },
      onBeforeSendHeaders: handler => { localSession.headers = handler; state[prefix ? `${prefix}Headers` : 'headers'] = handler; },
      onCompleted: () => {}, onErrorOccurred: () => {},
    };
    return localSession;
  };
  state.trashed = [];
  const electron = { shell: { trashItem: async file => { state.trashed.push(file); } }, app, nativeTheme, ipcMain: new EventEmitter(), BrowserWindow: Window, WebContentsView: StartView, session: { fromPartition }, screen, platform,
    setTimer(callback, milliseconds) { const timer = { callback, milliseconds, unref() {} }; state.timers.push(timer); return timer; },
    clearTimer(timer) { if (timer) timer.cleared = true; },
    Menu: { buildFromTemplate: template => ({ template, popup: options => state.menuPopups.push({ template, options }) }),
      setApplicationMenu: menu => { state.applicationMenu = menu; state.applicationMenus.push(menu); } },
    dialog: { showErrorBox: (_title, message) => state.errors.push(message), showMessageBox: async () => ({ response: await restartResponse }) } };
  state.ipcHandlers = new Map();
  electron.ipcMain.handle = (name, handler) => { state.ipcHandlers.set(name, handler); if (name === 'funds-trace:updates') state.updateRequest = handler; };
  const policy = { ...require('../host-policy.cjs'), launchConfig: input => input };
  // Main watches knowledge/removed as soon as the backend starts. Keep
  // both its startup scan and later events local to this simulated Main.
  const filesystem = { mkdir,
    readdir: async folder => {
      assert.equal(folder, state.knowledgeWatch.folder);
      return state.knowledgeWatch.files.splice(0);
    },
    mkdtemp: async () => path.join(os.tmpdir(), 'FundsTrace owned temporary'),
    rm: async root => { state.removed.push(root); } };
  const source = fs.readFileSync(path.join(__dirname, '../main.cjs'), 'utf8');
  vm.runInNewContext(source, { require: name => {
    if (name === 'electron') return electron;
    if (name === 'node:os') return { ...os, totalmem: () => totalMemory };
    if (name === './host-policy.cjs') return policy;
    if (name === './appearance.cjs') return require('../appearance.cjs');
    if (name === './source-copies.cjs') return require('../source-copies.cjs');
    if (name === './file-transfer.cjs') return require('../file-transfer.cjs');
    if (name === './models.cjs') return { ...require('../models.cjs'), modelService: options => {
      // Never touch the network or a real models directory from the Main harness.
      state.modelOptions = options;
      const snapshot = { phase: options.enabled ? 'idle' : 'unavailable', percent: 0, auto: true, errorCode: '', importCode: '', ready: 0, total: 3 };
      return state.models = { inits: 0, disposes: 0, actions: [], snapshot: () => ({ ...snapshot }),
        init() { this.inits++; return Promise.resolve(); }, async dispose() { this.disposes++; },
        async action(action, owner) { this.actions.push({ action, owner }); return { ...snapshot }; } };
    } };
    if (name === './updates.cjs') return { ...require('../updates.cjs'), createUpdater: () => ({ updater, cancelCheck() {} }) };
    if (name === './window-shell.cjs') {
      const shell = require('../window-shell.cjs');
      return { ...shell, createWindowShell: options => shell.createWindowShell(options, electron) };
    }
    if (name === './startup.cjs') {
      const startup = require('../startup.cjs');
      return { agentStartup: startup.agentStartup, createStartup: (win, options) => startup.createStartup(win, options, electron),
        waitForWorkbench: (win, url, dependencies = {}) => startup.waitForWorkbench(win, url, { ...electron, ...dependencies }) };
    }
    if (name === './preferences.cjs') return { ...require('../preferences.cjs'), preferenceStore: () => ({
      getItem: key => preferenceValues.get(key) ?? null,
      setItem: (key, value) => { assert.equal(require('../preferences.cjs').validPreference(key, value), true); preferenceValues.set(key, value); return true; },
      removeItem: key => preferenceValues.delete(key),
    }) };
    if (name === 'node:fs') return { ...fs,
      watch(folder, changed) {
        state.knowledgeWatch = { folder, changed, files: [] };
        return { unref() { return this; } };
      },
    };
    if (name === 'node:fs/promises') return filesystem;
    if (name === './backend.cjs') return { startBackend: (_config, options) => {
      state.backendStarts++; state.backendOptions = options;
      return { ready: ready.promise, stop: async () => { state.backendStops++; return await stopBackend(); } };
    } };
    if (name === './runtime-unpack.cjs' && runtimeUnpack) return { runtimeUnpack };
    return require(name);
  }, clearInterval, setInterval, setImmediate, clearTimeout, __dirname: path.resolve(__dirname, '..'),
    // The VM has no installed adapter. Complete the two-second failure
    // notice in the next turn so updater and model checks see the reveal.
    setTimeout: (callback, delay, ...args) => app.isPackaged && delay === 2000
      ? setImmediate(callback, ...args) : setTimeout(callback, delay, ...args),
    console: { ...console, info: (tag, value) => { if (tag === '[startup]') state.startupTimes.push(JSON.parse(value)); } },
    process: { uptime: () => 1.234, argv: ['FundsTrace', ...(synthetic ? ['--synthetic'] : []), ...(recovery ? ['--no-agent'] : [])], env, platform } });
  return { app, state, ready, screen, nativeTheme, ipcMain: electron.ipcMain, flush: async () => { for (let i = 0; i < 5; i++) await new Promise(resolve => setImmediate(resolve)); } };
}

test('the removed-library watcher reads only its own synthetic directory', async () => {
  const harness = mainHarness();
  await harness.flush();
  harness.ready.resolve({ origin, token: 'synthetic-never-log' });
  await harness.flush();
  const { knowledgeWatch, trashed } = harness.state;
  const folder = path.join(harness.app.getPath('userData'), 'data-v2', 'knowledge', 'removed');
  assert.equal(knowledgeWatch.folder, folder);
  assert.deepEqual(trashed, []);
  knowledgeWatch.files.push('synthetic-library');
  knowledgeWatch.changed();
  await harness.flush();
  assert.deepEqual(trashed, [path.join(folder, 'synthetic-library')]);
  harness.app.quit(); await harness.flush();
});

test('only the first window on the 16 GB tier receives optional startup work, with numeric timing only', async () => {
  for (const gb of [8, 13, 14, 16]) {
    const harness = mainHarness({ totalMemory: gb * 1024 ** 3 });
    await harness.flush();
    harness.ready.resolve({ origin, token: 'synthetic-never-log' });
    await harness.flush();
    const [primary] = harness.state.windows;
    const opts = win => win.businessView.options.webPreferences.additionalArguments;
    assert.equal(opts(primary).includes('--fundstrace-startup-prewarm'), gb >= 14);
    assert.ok(!opts(primary).includes('--fundstrace-agent-preview'), 'no change to the Agent opt-in');
    primary.businessView.popup({ url: origin + '/analysis?case_id=1' });
    await harness.flush();
    const secondary = harness.state.windows[1];
    assert.ok(!opts(secondary).includes('--fundstrace-startup-prewarm'));
    assert.deepEqual(harness.state.startupTimes, ['backend-ready', 'workbench-ready', 'entered']
      .map(phase => ({phase, sinceLaunchMs:1234})));
    secondary.close(); primary.close(); await harness.flush();
  }
});

test('the normal installed entry starts the Agent without a command-line opt-in', async () => {
  const calls = [];
  const harness = mainHarness({ updater: Object.assign(new EventEmitter(), { checkForUpdates: async () => null }),
    runtimeUnpack: () => ({
      start: role => calls.push(role),
      state: () => ({ harness: { state: 'preparing', done: 0, total: 1 } }),
      close: () => calls.push('close'),
    }) });
  await harness.flush();
  assert.deepEqual(calls, ['harness']);
  harness.app.quit(); await harness.flush();
  assert.deepEqual(calls, ['harness', 'close']);
});

test('the Harness unpacking: older trees are cleared with the panel off, and quitting stops it before anything else', async () => {
  const calls = [];
  // An installed build started with the explicit recovery flag.
  const harness = mainHarness({ recovery: true, updater: Object.assign(new EventEmitter(), { checkForUpdates: async () => null }),
    stopBackend: async () => { calls.push('backend-stop'); return true; },
    runtimeUnpack: options => { calls.push('created'); assert.equal(typeof options.localAppData, 'string');
      return { clean: async () => { calls.push('clean'); }, close: () => { calls.push('close'); },
        ready: async () => { throw Error('not with the panel off'); }, state: () => ({ harness: { state: 'idle', done: 0, total: 0 } }) }; } });
  await harness.flush(); harness.ready.resolve({ origin: 'http://127.0.0.1:55123', token: 'synthetic-only-token' }); await harness.flush();
  assert.deepEqual(calls, ['created', 'clean'], 'panel off: one instance, older trees cleared, nothing prepared');
  harness.app.quit(); await harness.flush();
  assert.deepEqual(calls, ['created', 'clean', 'close', 'backend-stop'], 'quit stops the unpacking first');
});

test('Main uses the packaged brand asset for startup and analysis windows and the macOS dock', async () => {
  const builder = require('../electron-builder.cjs');
  for (const platform of ['win32', 'darwin', 'linux']) {
    const harness = mainHarness({ platform }); await harness.flush();
    const relative = `assets/icon.${platform === 'win32' ? 'ico' : 'png'}`;
    const icon = path.resolve(__dirname, '..', relative);
    assert.ok(builder.files.includes(relative), 'runtime icon must be present in the distributed host');
    assert.equal(harness.state.windows[0].options.icon, icon);
    assert.equal(harness.state.dockIcon, platform === 'darwin' ? icon : undefined);
    harness.ready.resolve({ origin, token: 'main-only-test-token' }); await harness.flush();
    harness.state.windows[0].businessView.popup({ url: `${origin}/analysis?case_id=1` }); await harness.flush();
    assert.equal(harness.state.windows[1].options.icon, icon);
    for (const win of harness.state.windows) win.close();
    await harness.flush();
    assert.deepEqual(harness.state.errors, []);
  }
});

test('Main restores the user normal size and maximum state without analysis windows overwriting it', async () => {
  const preferenceValues = new Map();
  const first = mainHarness({ preferenceValues }); await first.flush();
  const win = first.state.windows[0];
  assert.deepEqual(win.bounds, { x: 240, y: 115, width: 1440, height: 810 });
  const chosen = { x: 80, y: 70, width: 1520, height: 900 };
  // The proposed Win32 outer rectangle includes hidden frame borders; only
  // completed logical bounds may be restored through Electron's constructor.
  win.emit('will-resize', {}, { x: 72, y: 70, width: 1536, height: 908 });
  win.setBounds(chosen); win.emit('resized');
  first.ready.resolve({ origin: 'http://127.0.0.1:54321', token: 'synthetic' }); await first.flush();
  win.businessView.popup({ url: 'http://127.0.0.1:54321/analysis' }); await first.flush();
  const child = first.state.windows[1];
  child.emit('will-resize', {}, { x: 0, y: 0, width: 1800, height: 1000 }); child.close();
  assert.equal(preferenceValues.has('fund_window_state'), false);
  win.maximize(); win.close(); await first.flush();
  assert.deepEqual(JSON.parse(preferenceValues.get('fund_window_state')), { bounds: chosen, maximized: true });
  const second = mainHarness({ preferenceValues }); await second.flush();
  const reopened = second.state.windows[0];
  assert.deepEqual(reopened.bounds, chosen);
  assert.equal(reopened.isMaximized(), true);
  assert.ok(second.state.startupViews[0].file, 'startup is loaded before restored maximize shows the window');
  reopened.maximized = false; reopened.emit('unmaximize'); reopened.close(); await second.flush();
  assert.deepEqual(JSON.parse(preferenceValues.get('fund_window_state')), { bounds: chosen, maximized: false });
});

test('saved preferences survive temporary DPI constraints and disconnected-display recovery', async () => {
  const chosen = { x: -1800, y: 50, width: 1500, height: 880 };
  const preferenceValues = new Map([['fund_window_state', JSON.stringify({ bounds: chosen, maximized: false })]]);
  const small = mainHarness({ preferenceValues, initialDisplay: { id: 2, scaleFactor: 1.5,
    workArea: { x: 0, y: 0, width: 960, height: 500 } } }); await small.flush();
  const win = small.state.windows[0];
  assert.deepEqual(win.bounds, { x: 0, y: 0, width: 960, height: 500 });
  small.state.display = { id: 2, scaleFactor: 2, workArea: { x: 0, y: 0, width: 683, height: 344 } };
  small.screen.emit('display-metrics-changed', {}, small.state.display, ['scaleFactor']);
  assert.deepEqual(win.bounds, { x: 0, y: 0, width: 683, height: 344 });
  win.close(); await small.flush();
  assert.deepEqual(JSON.parse(preferenceValues.get('fund_window_state')).bounds, chosen,
    'automatic fit must not permanently shrink the user preference');
  const large = mainHarness({ preferenceValues }); await large.flush();
  assert.deepEqual(large.state.windows[0].bounds, { ...chosen, x: 0 });
  large.state.windows[0].close(); await large.flush();
});

test('Main adapts existing windows after DPI/work-area changes while retaining bounds that still fit', async () => {
  const harness = mainHarness(); await harness.flush();
  const win = harness.state.windows[0];
  win.bounds = { x: 200, y: 100, width: 1100, height: 750 };
  harness.state.display = { id: 1, workArea: { x: 0, y: 0, width: 960, height: 500 } };
  harness.screen.emit('display-metrics-changed', {}, harness.state.display, ['scaleFactor', 'workArea']);
  assert.deepEqual(win.minimum, [960, 500]);
  assert.deepEqual(win.bounds, { x: 0, y: 0, width: 960, height: 500 });
  assert.equal(win.boundsChanges.length, 1);
  harness.state.display = { id: 1, workArea: { x: 0, y: 0, width: 1920, height: 1040 } };
  win.bounds = { x: 50, y: 70, width: 1400, height: 760 };
  harness.screen.emit('display-metrics-changed', {}, harness.state.display, ['workArea']);
  assert.deepEqual(win.minimum, [1280, 720]);
  assert.deepEqual(win.bounds, { x: 50, y: 70, width: 1400, height: 760 });
  assert.equal(win.boundsChanges.length, 1, 'a valid user size and position must not be reset');
  win.close(); await harness.flush();
  assert.equal(harness.screen.listenerCount('display-metrics-changed'), 0);
  assert.equal(harness.screen.listenerCount('display-removed'), 0);
});

test('Main fits a new display or removed-display recovery without trapping movement inside the old display', async () => {
  const harness = mainHarness(); await harness.flush();
  const win = harness.state.windows[0];
  win.bounds = { x: 1000, y: 60, width: 1200, height: 760 };
  win.emit('move');
  assert.equal(win.boundsChanges.length, 0, 'normal dragging must reach the next display');
  harness.state.display = { id: 2, workArea: { x: 1920, y: 20, width: 960, height: 500 } };
  win.bounds = { x: 2100, y: 100, width: 1200, height: 760 };
  win.emit('move');
  assert.deepEqual(win.minimum, [960, 500]);
  assert.deepEqual(win.bounds, { x: 1920, y: 20, width: 960, height: 500 });
  harness.state.display = { id: 1, workArea: { x: 0, y: 0, width: 1920, height: 1040 } };
  harness.screen.emit('display-removed', {}, { id: 2 });
  assert.deepEqual(win.bounds, { x: 640, y: 20, width: 1280, height: 720 });
  const changes = win.boundsChanges.length;
  win.maximized = true;
  win.bounds = { x: -8, y: -8, width: 1936, height: 1056 };
  harness.screen.emit('display-metrics-changed', {}, harness.state.display, ['workArea']);
  assert.equal(win.boundsChanges.length, changes, 'the window manager owns maximized bounds');
  win.maximized = false;
  win.emit('unmaximize');
  assert.deepEqual(win.bounds, { x: 0, y: 0, width: 1920, height: 1040 }, 'restoring normal bounds rechecks the current work area');
  win.fullscreen = true;
  win.bounds = { x: -8, y: -8, width: 1936, height: 1056 };
  harness.screen.emit('display-metrics-changed', {}, harness.state.display, ['workArea']);
  assert.equal(win.boundsChanges.length, changes + 1, 'the window manager owns fullscreen bounds');
  win.fullscreen = false;
  win.emit('leave-full-screen');
  assert.deepEqual(win.bounds, { x: 0, y: 0, width: 1920, height: 1040 });
  win.close(); await harness.flush();
  assert.equal(win.listenerCount('move'), 0);
  assert.equal(win.listenerCount('unmaximize'), 0);
});

test('empty-case minimap disables camera commands while preserving disclosure and rejecting stale statistics', async () => {
  const nodes = new Map();
  const node = selector => {
    if (!nodes.has(selector)) {
      const classes = new Set();
      const element = { id: selector.slice(1), style: {}, dataset: {}, hidden: false, disabled: false, attributes: {},
        classList: { toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name), remove: name => classes.delete(name), contains: name => classes.has(name) },
        querySelectorAll: () => [], contains: () => false, addEventListener() {}, removeEventListener() {}, focus() {},
        setAttribute(name, value) { this.attributes[name] = value; }, getAttribute(name) { return this.attributes[name]; } };
      if (selector === '#annotationDialog') Object.assign(element, {
        open: false, close() { this.open = false; },
      });
      nodes.set(selector, element);
    }
    return nodes.get(selector);
  };
  const stats = deferred();
  const context = vm.createContext({ document: { querySelector: node, querySelectorAll: () => [], getElementById: id => node('#' + id) },
    window: { location: { href: `${origin}/?case_id=1`, search: '?case_id=1' }, history: { replaceState() {} }, addEventListener() {} },
    localStorage: { getItem: () => null, setItem() {} }, FundsMoney: { count: String }, URL, URLSearchParams, clearTimeout, setTimeout,
    fetch: async () => ({ ok: true, headers: { get: () => 'application/json' }, json: () => stats.promise }) });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../static/minimap-navigation.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../../static/app.js'), 'utf8'), context);
  const run = source => vm.runInContext(source, context);
  const annotationDialog = node('#annotationDialog'); annotationDialog.open = true;
  run('selectCase(1); bindMinimapNavigation(); minimapNavigation.setExpanded(true);');
  const populated = () => run(`state.stats = { flows: 3 }; state.graphLoading = false;
    state.graph = { clear() {}, getZoom: () => 1 }; state.graphView.nodeItems.set('SYN-NODE', {}); updateHeader();`);
  populated();
  assert.equal(annotationDialog.open, false, 'case selection closes the previous annotation dialog');
  const panel = node('#graphMinimapPanel'), button = node('#btnMinimap'), wrap = node('#canvasWrap');
  const toggle = node('#btnMinimapToggle'), camera = ['#btnMinimapZoomOut', '#minimapZoomValue', '#btnMinimapZoomIn', '#btnMinimapFit'].map(node);
  assert.equal(wrap.classList.contains('case-empty'), false);
  assert.equal(button.disabled, false);
  assert.ok(camera.every(control => !control.disabled));
  const pending = run('refreshStats()');
  run('selectCase(2)');
  assert.equal(wrap.classList.contains('case-empty'), true, 'case selection revokes the previous graph before statistics arrive');
  assert.ok(camera.every(control => control.disabled), 'empty/loading graph cannot receive camera commands');
  assert.equal(node('#emptyHint').style.display, 'none', 'a case in flight has no verified zero');
  assert.equal(button.disabled, false); assert.equal(toggle.disabled, false, 'disclosure remains usable');
  assert.equal(button.attributes['aria-pressed'], 'true');
  assert.equal(panel.hidden, false, 'the capsule stays available across case changes');
  stats.resolve({ flows: 3 }); await pending;
  assert.equal(wrap.classList.contains('case-empty'), true, 'late results from the old case cannot restore its graph');
  assert.equal(node('#emptyHint').style.display, 'none', 'the old result cannot establish emptiness either');
  assert.ok(camera.every(control => control.disabled));
  populated();
  assert.equal(wrap.classList.contains('case-empty'), false);
  assert.equal(button.disabled, false);
  assert.equal(button.attributes['aria-pressed'], 'true');
  assert.ok(camera.every(control => !control.disabled));
  run('minimapNavigation.setExpanded(false); selectCase(1);'); populated();
  assert.equal(node('#graphMinimapPopover').hidden, true, 'a user-collapsed map stays collapsed across case changes');
  assert.equal(panel.hidden, false, 'collapsed map retains its independent camera capsule');
  assert.equal(button.attributes['aria-pressed'], 'false');
});

test('Main shows a restricted startup window before backend readiness and focuses it on a second launch', async () => {
  const harness = mainHarness(); await harness.flush();
  const { state } = harness;
  assert.equal(state.backendStarts, 1);
  assert.equal(state.windows.length, 1, 'slow backend must still have a visible application window');
  const win = state.windows[0];
  assert.ok(win.shown > 0);
  const startup = state.startupViews[0];
  assert.ok(startup.file.endsWith(path.join('startup', 'index.html')));
  assert.equal(startup.backgroundColor, 'rgba(0, 0, 0, 0)');
  assert.equal(win.businessView.loads.length, 0, 'backend preparation must not replace the local overlay');
  assert.equal(win.options.webPreferences.sandbox, true);
  assert.equal(win.options.webPreferences.contextIsolation, true);
  assert.equal(win.options.webPreferences.nodeIntegration, false);
  let response;
  const request = { url: startup.webContents.getURL(), resourceType: 'mainFrame', webContentsId: startup.webContents.id };
  state.startupRequest(request, value => { response = value; }); assert.equal(response.cancel, false);
  for (const url of ['https://example.com/', `${origin}/api/cases`, 'file:///etc/passwd']) {
    state.startupRequest({ ...request, url }, value => { response = value; }); assert.equal(response.cancel, true);
  }
  state.request(request, value => { response = value; }); assert.equal(response.cancel, true, 'business session cannot load local files');
  state.startupHeaders({ ...request, requestHeaders: { [HEADER]: 'renderer-supplied' } }, value => { response = value; });
  assert.equal(response.requestHeaders[HEADER], undefined);
  harness.app.emit('second-instance'); assert.equal(win.focused, 1); assert.equal(win.restored, true);
  harness.ready.resolve({ origin, token: 'main-only-test-token' }); await harness.flush();
  assert.deepEqual(win.businessView.loads, [`${origin}/`]);
  assert.equal(startup.destroyed, true);
  assert.deepEqual(win.contentView.children, [win.businessView]);
  assert.ok(win.businessView.webContents.focusCount > 0);
  state.startupRequest(request, value => { response = value; }); assert.equal(response.cancel, true, 'startup session is unavailable after dismissal');
  state.headers({ ...request, webContentsId: win.businessView.webContents.id, url: `${origin}/api/cases`, requestHeaders: {} }, value => { response = value; });
  assert.equal(response.requestHeaders[HEADER], 'main-only-test-token');
  assert.ok(!startup.webContents.getURL().includes('main-only-test-token'));
  win.close(); await harness.flush(); assert.equal(state.backendStops, 1); assert.equal(state.quitCount, 1);
});

test('closing during preparation removes owned temporary state and never launches a late backend', async () => {
  const directory = deferred();
  const harness = mainHarness({ mkdir: () => directory.promise, synthetic: true }); await harness.flush();
  assert.equal(harness.state.windows.length, 1);
  harness.state.windows[0].close(); await harness.flush();
  assert.equal(harness.state.quitCount, 0, 'quit waits for preparation cleanup');
  directory.resolve(); await harness.flush();
  assert.equal(harness.state.backendStarts, 0);
  assert.equal(harness.state.removed.length, 1);
  assert.equal(harness.state.quitCount, 1);
});

test('startup waits for initialized main workbench, rejects unrelated frames and keeps its overlay through the fade', async () => {
  const harness = mainHarness({ workbenchReady: false, completeStartup: false }); await harness.flush();
  const win = harness.state.windows[0], view = harness.state.startupViews[0];
  const localEvent = { sender: view.webContents, senderFrame: view.webContents.mainFrame };
  harness.ipcMain.emit('funds-trace:startup', localEvent, 'complete');
  assert.equal(view.destroyed, undefined, 'an early completion must not dismiss the loading surface');
  harness.ready.resolve({ origin, token: 'main-only-test-token' }); await harness.flush();
  assert.equal(view.messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready').length, 0, 'backend health and did-finish-load are not workbench readiness');
  const valid = { sender: win.businessView.webContents, senderFrame: win.businessView.webContents.mainFrame };
  for (const event of [localEvent, { sender: win.webContents, senderFrame: win.webContents.mainFrame },
    { ...valid, senderFrame: { url: `${origin}/` } }, { ...valid, sender: {} }]) {
    harness.ipcMain.emit('funds-trace:workbench', event, 'ready');
  }
  await harness.flush(); assert.equal(view.messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready').length, 0);
  harness.ipcMain.emit('funds-trace:workbench', valid, 'ready'); await harness.flush();
  assert.deepEqual(view.messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready'), [{ channel: 'funds-trace:startup', value: 'ready' }]);
  assert.equal(view.destroyed, undefined, 'the real app remains covered until the renderer finishes fading');
  harness.ipcMain.emit('funds-trace:startup', valid, 'complete');
  harness.ipcMain.emit('funds-trace:startup', { ...localEvent, senderFrame: { url: view.webContents.getURL() } }, 'complete');
  assert.equal(view.destroyed, undefined);
  harness.ipcMain.emit('funds-trace:startup', localEvent, 'complete'); await harness.flush();
  assert.equal(view.destroyed, true);
  assert.deepEqual(win.contentView.children, [win.businessView]);
  assert.equal(harness.ipcMain.listenerCount('funds-trace:startup'), 0);
  assert.equal(harness.ipcMain.listenerCount('funds-trace:workbench'), 0);
  win.close(); await harness.flush();
});

test('startup overlay follows full content bounds through resize and releases its listeners on cancel', async () => {
  const harness = mainHarness({ workbenchReady: false }); await harness.flush();
  const win = harness.state.windows[0], view = harness.state.startupViews[0];
  assert.deepEqual(view.bounds, { x: 0, y: 0, width: 1440, height: 750 });
  win.bounds = { x: -100, y: 30, width: 683, height: 344 };
  win.contentView.emit('bounds-changed');
  assert.deepEqual(view.bounds, { x: 0, y: 0, width: 683, height: 284 });
  assert.equal(view.options.webPreferences.sandbox, true);
  assert.equal(view.options.webPreferences.nodeIntegration, false);
  assert.equal(view.popup({ url: 'https://example.com' }).action, 'deny');
  let permission;
  harness.state.startupPermission(view.webContents, 'clipboard-read', value => { permission = value; });
  assert.equal(permission, false);
  win.close(); await harness.flush();
  assert.equal(view.destroyed, true);
  assert.equal(win.listenerCount('resize'), 0);
  assert.equal(win.contentView.listenerCount('bounds-changed'), 0);
  assert.equal(harness.ipcMain.listenerCount('funds-trace:startup'), 0);
});

test('Main hides native caption chrome during full-window startup and restores the 44 DIP caption on completion', async () => {
  const harness = mainHarness({ workbenchReady: false, completeStartup: false }); await harness.flush();
  const win = harness.state.windows[0], root = win.webContents, business = win.businessView;
  const startup = harness.state.startupViews[0];
  const rootUrl = root.getURL();
  assert.ok(rootUrl.endsWith('/titlebar/index.html'));
  assert.notEqual(root, business.webContents);
  assert.deepEqual(win.options.titleBarOverlay, { color: '#00000000', symbolColor: '#00000000', height: 44 });
  assert.equal(win.options.titleBarStyle, 'hidden');
  assert.equal(win.menu, null);
  assert.deepEqual(startup.bounds, { x: 0, y: 0, width: 1440, height: 750 });
  assert.equal(business.bounds.y, 44);
  assert.notEqual(win.options.webPreferences.session, business.options.webPreferences.session);
  assert.notEqual(win.options.webPreferences.session, startup.options.webPreferences.session);
  root.emit('before-input-event', {preventDefault() {}}, {type:'keyDown',key:'F10'});
  assert.equal(harness.state.menuPopups.length, 0, 'startup caption menu stays unavailable');
  harness.ready.resolve({ origin, token: 'business-only-synthetic-token' }); await harness.flush();
  assert.equal(win.webContents, root);
  assert.equal(root.getURL(), rootUrl);
  assert.equal(win.fileLoads.length, 1);
  assert.deepEqual(win.loads, [], 'the caption never navigates to a backend page');
  assert.deepEqual(business.loads, [`${origin}/`]);
  for (const event of [{ sender: root, senderFrame: root.mainFrame },
    { sender: business.webContents, senderFrame: { url: business.webContents.getURL() } }]) {
    harness.ipcMain.emit('funds-trace:workbench', event, 'ready');
  }
  await harness.flush();
  assert.deepEqual(startup.messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready'), [], 'only the current business main frame can unlock the handoff');
  assert.deepEqual(startup.messages.filter(item => item.channel === 'funds-trace:startup').map(item => item.value), ['backend', 'workbench', 'data'],
    'the curtain receives only real startup stages before readiness');
  const captionMessages = [...win.messages];
  harness.ipcMain.emit('funds-trace:workbench', { sender: business.webContents, senderFrame: business.webContents.mainFrame }, 'ready');
  await harness.flush();
  assert.deepEqual(startup.messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready'), [{ channel: 'funds-trace:startup', value: 'ready' }]);
  assert.deepEqual(win.messages, captionMessages, 'the caption does not receive business readiness or fade commands');
  assert.equal(win.overlay, undefined, 'native overlay stays hidden until startup finishes');
  harness.ipcMain.emit('funds-trace:startup', { sender: startup.webContents, senderFrame: startup.webContents.mainFrame }, 'complete');
  await harness.flush();
  assert.deepEqual(win.overlay, { color: '#333333', symbolColor: '#eeeeee', height: 44 });
  assert.equal(win.webContents, root);
  assert.equal(root.getURL(), rootUrl);
  assert.equal(win.fileLoads.length, 1);
  assert.deepEqual(win.contentView.children, [business]);
  assert.equal(win.messages.at(-1).channel, 'funds-trace:appearance');
  assert.equal(root.focusCount, 0);
  let response;
  const backendRequest = { url: `${origin}/api/cases`, webContentsId: root.id, requestHeaders: {} };
  harness.state.request(backendRequest, value => { response = value; }); assert.equal(response.cancel, true);
  harness.state.headers(backendRequest, value => { response = value; }); assert.equal(response.requestHeaders[HEADER], undefined);
  harness.state.titlebarHeaders({ requestHeaders: { [HEADER]: 'renderer-supplied' } }, value => { response = value; });
  assert.equal(response.requestHeaders[HEADER], undefined);
  harness.state.headers({ ...backendRequest, webContentsId: business.webContents.id }, value => { response = value; });
  assert.equal(response.requestHeaders[HEADER], 'business-only-synthetic-token');
  assert.ok(!JSON.stringify(win.messages).includes('business-only-synthetic-token'));
  win.close(); await harness.flush();
  assert.equal(business.destroyed, true);
  assert.equal(harness.ipcMain.listenerCount('funds-trace:titlebar'), 0);

  const mac = mainHarness({ platform: 'darwin', workbenchReady: false, completeStartup: false }); await mac.flush();
  const macWin = mac.state.windows[0], macBusiness = macWin.businessView, macStartup = mac.state.startupViews[0];
  assert.equal(macWin.windowButtonVisibility, false);
  mac.ready.resolve({ origin, token: 'mac-synthetic-token' }); await mac.flush();
  mac.ipcMain.emit('funds-trace:workbench', { sender: macBusiness.webContents, senderFrame: macBusiness.webContents.mainFrame }, 'ready');
  await mac.flush();
  assert.equal(macWin.windowButtonVisibility, false);
  mac.ipcMain.emit('funds-trace:startup', { sender: macStartup.webContents, senderFrame: macStartup.webContents.mainFrame }, 'complete');
  await mac.flush();
  assert.equal(macWin.windowButtonVisibility, true);
  macBusiness.popup({ url: `${origin}/analysis?case_id=1` }); await mac.flush();
  assert.equal(mac.state.windows[1].windowButtonVisibility, undefined, 'secondary windows keep native window buttons visible');
  mac.state.windows[1].close(); macWin.close(); await mac.flush();
});

test('caption menus target the selected native window and its separate business renderer, including analysis windows', async () => {
  const harness = mainHarness(); await harness.flush();
  harness.ready.resolve({ origin, token: 'main-only-test-token' }); await harness.flush();
  const primary = harness.state.windows[0], primaryBusiness = primary.businessView.webContents;
  const primaryFocus = primaryBusiness.focusCount;
  primaryBusiness.emit('before-input-event', {preventDefault() {}}, {type:'keyDown',key:'F10'});
  const primaryMenu = harness.state.menuPopups.at(-1);
  assert.equal(primaryMenu.options.window, primary);
  assert.equal(primaryMenu.options.x, 8); assert.equal(primaryMenu.options.y, 44);
  assert.equal(primaryBusiness.focusCount, primaryFocus + 1);
  assert.equal(primary.webContents.focusCount, 0);
  assert.equal(primary.businessView.popup({ url: `${origin}/analysis?case_id=1` }).action, 'deny');
  await harness.flush();
  const analysis = harness.state.windows[1], analysisBusiness = analysis.businessView.webContents;
  assert.notEqual(analysisBusiness, analysis.webContents);
  assert.notEqual(analysisBusiness, primaryBusiness);
  assert.deepEqual(analysis.businessView.loads, [`${origin}/analysis?case_id=1`]);
  assert.deepEqual(analysis.loads, []);
  assert.equal(analysis.fileLoads.length, 1);
  assert.ok(analysis.webContents.getURL().endsWith('/titlebar/index.html'));
  assert.equal(analysis.options.webPreferences.session === primary.options.webPreferences.session, false);
  assert.equal(analysis.businessView.options.webPreferences.session, primary.businessView.options.webPreferences.session);
  const originalPrimaryLoads = [...primary.businessView.loads];
  const originalPrimaryFocus = primaryBusiness.focusCount;
  const analysisFocus = analysisBusiness.focusCount;
  analysisBusiness.emit('before-input-event', {preventDefault() {}}, {type:'keyDown',key:'F10'});
  const analysisMenu = harness.state.menuPopups.at(-1);
  assert.equal(analysisMenu.options.window, analysis);
  assert.equal(analysisBusiness.focusCount, analysisFocus + 1);
  assert.equal(primaryBusiness.focusCount, originalPrimaryFocus);
  const fileMenu = analysisMenu.template.find(item => item.label === '文件');
  fileMenu.submenu.find(item => item.label === '案件与导入').click(); await harness.flush();
  assert.deepEqual(analysis.businessView.loads, [`${origin}/analysis?case_id=1`, `${origin}/?page=cases`]);
  assert.deepEqual(primary.businessView.loads, originalPrimaryLoads);
  const viewMenu = analysisMenu.template.find(item => item.label === '显示');
  viewMenu.submenu.find(item => item.label === '放大').click();
  assert.equal(analysisBusiness.getZoomLevel(), .5);
  assert.equal(analysis.webContents.getZoomLevel(), 0);
  assert.equal(primaryBusiness.getZoomLevel(), 0);
  viewMenu.submenu.find(item => item.label === '实际大小').click();
  for (const source of [analysisBusiness, analysis.webContents]) {
    let prevented = 0;
    source.emit('before-input-event', { preventDefault() { prevented++; } }, { type: 'keyDown', key: '=', control: true, shift: true });
    assert.equal(analysisBusiness.getZoomLevel(), .5, 'Ctrl+Shift+= changes only the selected business renderer');
    assert.equal(analysis.webContents.getZoomLevel(), 0);
    source.emit('before-input-event', { preventDefault() { prevented++; } }, { type: 'keyDown', key: '0', control: true });
    assert.equal(analysisBusiness.getZoomLevel(), 0);
    assert.equal(analysis.webContents.getZoomLevel(), 0);
    assert.equal(prevented, 2);
  }
  assert.equal(primaryBusiness.getZoomLevel(), 0);
  for (const win of harness.state.windows) win.close();
  await harness.flush();
  assert.equal(harness.ipcMain.listenerCount('funds-trace:titlebar'), 0);
});

test('Windows F10 and a standalone Alt release open the caption menu without consuming context or combined shortcuts', async () => {
  const harness = mainHarness(); await harness.flush();
  const win = harness.state.windows[0], business = win.businessView.webContents;
  const input = (source, type, key, modifiers = {}) => {
    let prevented = 0;
    source.emit('before-input-event', { preventDefault() { prevented++; } }, { type, key, ...modifiers });
    return prevented;
  };
  for (const source of [win.webContents, business]) {
    assert.equal(input(source, 'keyDown', 'F10'), 0);
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    assert.equal(input(source, 'keyUp', 'Alt'), 0);
  }
  assert.deepEqual(harness.state.menuPopups, [], 'all menu keyboard entry points stay inactive during startup');
  input(win.webContents, 'keyDown', 'Alt', { alt: true });
  harness.ready.resolve({ origin, token: 'main-only-test-token' }); await harness.flush();
  assert.equal(input(win.webContents, 'keyUp', 'Alt'), 0, 'an Alt press during startup cannot arm the ready menu');
  for (const source of [win.webContents, business]) {
    let count = harness.state.menuPopups.length;
    assert.equal(input(source, 'keyDown', 'F10'), 1);
    assert.equal(harness.state.menuPopups.length, ++count);
    assert.equal(harness.state.menuPopups.at(-1).options.window, win);
    assert.equal(input(source, 'keyUp', 'F10'), 0);
    assert.equal(input(source, 'keyDown', 'F10', { shift: true }), 0, 'Shift+F10 retains the native context-menu shortcut');
    assert.equal(input(source, 'keyDown', 'F10', { control: true }), 0);
    assert.equal(input(source, 'keyUp', 'Alt'), 0, 'an unmatched Alt release is inactive');
    assert.equal(harness.state.menuPopups.length, count);
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    assert.equal(harness.state.menuPopups.length, count, 'Alt opens only on its standalone release');
    assert.equal(input(source, 'keyUp', 'Alt'), 1);
    assert.equal(harness.state.menuPopups.length, ++count);
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    assert.equal(input(source, 'keyDown', 'f', { alt: true }), 0);
    assert.equal(input(source, 'keyUp', 'f', { alt: true }), 0);
    assert.equal(input(source, 'keyUp', 'Alt'), 0);
    assert.equal(input(source, 'keyDown', 'F10', { alt: true }), 0);
    assert.equal(input(source, 'keyUp', 'a'), 0);
    assert.equal(harness.state.menuPopups.length, count, 'Alt combinations and unrelated key releases do not open a menu');
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    source.emit('before-mouse-event', {}, { type: 'mouseDown', button: 'left', modifiers: ['alt'] });
    source.emit('before-mouse-event', {}, { type: 'mouseUp', button: 'left', modifiers: ['alt'] });
    assert.equal(input(source, 'keyUp', 'Alt'), 0);
    assert.equal(harness.state.menuPopups.length, count, 'Alt held for a mouse press is a pointer modifier and opens no menu on release');
    // Windows repeats the key-down of a held Alt for as long as a drag lasts.
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true, isAutoRepeat: true }), 0);
    source.emit('before-mouse-event', {}, { type: 'mouseDown', button: 'left', modifiers: ['alt'] });
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true, isAutoRepeat: true }), 0);
    source.emit('before-mouse-event', {}, { type: 'mouseUp', button: 'left', modifiers: ['alt'] });
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true, isAutoRepeat: true }), 0);
    assert.equal(input(source, 'keyUp', 'Alt'), 0);
    assert.equal(harness.state.menuPopups.length, count, 'a repeated Alt key-down during a drag does not arm the menu again');
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true, isAutoRepeat: true }), 0);
    assert.equal(input(source, 'keyUp', 'Alt'), 1, 'a long standalone Alt still opens the menu once');
    assert.equal(harness.state.menuPopups.length, ++count);
    assert.equal(input(source, 'keyDown', 'Alt', { alt: true }), 0);
    source.emit('before-mouse-event', {}, { type: 'mouseMove', modifiers: ['alt'] });
    assert.equal(input(source, 'keyUp', 'Alt'), 1, 'moving the pointer alone does not cancel the standalone Alt menu');
    assert.equal(harness.state.menuPopups.length, ++count);
  }
  assert.equal(win.webContents.focusCount, 0);
  assert.ok(business.focusCount > 0);
  win.close(); await harness.flush();
});

test('macOS system display-menu callbacks follow the focused analysis business window dynamically', async () => {
  const harness = mainHarness({ platform: 'darwin' }); await harness.flush();
  harness.ready.resolve({ origin, token: 'main-only-test-token' }); await harness.flush();
  const primary = harness.state.windows[0], primaryBusiness = primary.businessView.webContents;
  const applicationMenu = harness.state.applicationMenu;
  const displayMenu = applicationMenu.template.find(item => item.label === '显示');
  const command = label => displayMenu.submenu.find(item => item.label === label).click();
  primaryBusiness.setZoomLevel(1);
  primary.businessView.popup({ url: `${origin}/analysis?case_id=2` }); await harness.flush();
  const analysis = harness.state.windows[1], analysisBusiness = analysis.businessView.webContents;
  analysis.focus();
  assert.equal(analysis.isFocused(), true);
  assert.equal(primary.isFocused(), false);
  assert.equal(harness.state.applicationMenu, applicationMenu, 'the callbacks must select the active window without replacing the primary menu');
  command('重新加载');
  assert.equal(analysis.businessView.reloadCount, 1);
  assert.equal(primary.businessView.reloadCount, undefined);
  assert.equal(analysis.reloadCount, undefined);
  assert.equal(primary.reloadCount, undefined);
  analysisBusiness.setZoomLevel(2);
  command('实际大小'); assert.equal(analysisBusiness.getZoomLevel(), 0);
  command('放大'); assert.equal(analysisBusiness.getZoomLevel(), .5);
  command('缩小'); assert.equal(analysisBusiness.getZoomLevel(), 0);
  assert.equal(primaryBusiness.getZoomLevel(), 1);
  assert.equal(primary.webContents.getZoomLevel(), 0);
  assert.equal(analysis.webContents.getZoomLevel(), 0);
  command('全屏'); assert.equal(analysis.isFullScreen(), true); assert.equal(primary.isFullScreen(), false);
  command('全屏'); assert.equal(analysis.isFullScreen(), false);
  primary.focus();
  command('重新加载');
  assert.equal(primary.businessView.reloadCount, 1, 'the same callback follows a later focus change');
  assert.equal(analysis.businessView.reloadCount, 1);
  command('实际大小'); assert.equal(primaryBusiness.getZoomLevel(), 0);
  for (const win of harness.state.windows) win.close();
  await harness.flush();
});

test('failed workbench initialization keeps the safe error path and stops the owned service', async () => {
  const harness = mainHarness({ workbenchReady: false }); await harness.flush();
  harness.ready.resolve({ origin, token: 'not-in-error-message' }); await harness.flush();
  const win = harness.state.windows[0];
  harness.ipcMain.emit('funds-trace:workbench', { sender: win.businessView.webContents, senderFrame: win.businessView.webContents.mainFrame }, 'failed');
  await harness.flush();
  assert.equal(harness.state.startupViews[0].messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready').length, 0);
  assert.equal(harness.state.backendStops, 1);
  assert.equal(harness.state.errors.length, 1);
  assert.ok(!harness.state.errors[0].includes('not-in-error-message'));
  win.close(); await harness.flush();
});

test('a missing workbench signal or a stalled fade fails safely instead of silently entering the app', async () => {
  for (const workbenchReady of [false, true]) {
    const harness = mainHarness({ workbenchReady, completeStartup: false }); await harness.flush();
    harness.ready.resolve({ origin, token: 'not-visible' }); await harness.flush();
    const timer = harness.state.timers.find(timer => !timer.cleared);
    assert.equal(timer.milliseconds, workbenchReady ? 10_000 : 120_000);
    timer.callback(); await harness.flush();
    assert.equal(harness.state.errors.length, 1);
    assert.equal(harness.state.backendStops, 1);
    assert.equal(harness.state.startupViews[0].messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready').length, workbenchReady ? 1 : 0);
    if (workbenchReady) assert.equal(harness.state.startupViews[0].destroyed, true);
    harness.state.windows[0].close(); await harness.flush();
  }
});

test('workbench deadline stops startup even while the document navigation remains pending', async () => {
  for (const workbenchReady of [false, true]) {
    const harness = mainHarness({ workbenchReady, navigationPending: true }); await harness.flush();
    harness.ready.resolve({ origin, token: 'not-visible' }); await harness.flush();
    const timer = harness.state.timers.find(timer => !timer.cleared);
    assert.equal(timer?.milliseconds, 120_000, 'the deadline must also cover ready before navigation completion');
    timer.callback(); await harness.flush();
    try {
      assert.equal(harness.state.errors.length, 1);
      assert.equal(harness.state.backendStops, 1);
      assert.equal(harness.state.startupViews[0].messages.filter(item => item.channel === 'funds-trace:startup' && item.value === 'ready').length, 0);
      assert.equal(harness.ipcMain.listenerCount('funds-trace:workbench'), 0);
    } finally { harness.state.windows[0].close(); await harness.flush(); }
  }
});

test('closing a startup window stops its backend and ignores readiness arriving after close', async () => {
  const harness = mainHarness(); await harness.flush();
  const win = harness.state.windows[0]; assert.ok(win, 'startup window exists before readiness');
  win.close(); await harness.flush(); assert.equal(harness.state.backendStops, 1);
  harness.ready.resolve({ origin, token: 'never-rendered' }); await harness.flush();
  assert.equal(win.businessView.loads.length, 0); assert.equal(harness.state.windows.length, 1);
  assert.equal(harness.state.startupViews[0].destroyed, true);
  assert.deepEqual(harness.state.errors, []);
});

for (const [name, options] of [
  ['without a ready signal', { workbenchReady: false }],
  ['with navigation still pending', { workbenchReady: true, navigationPending: true }],
]) {
  test(`closing during workbench initialization ${name} stops once without a startup error`, async () => {
    const harness = mainHarness(options); await harness.flush();
    harness.ready.resolve({ origin, token: 'synthetic-main-only' }); await harness.flush();
    const win = harness.state.windows[0];
    assert.equal(win.businessView.loads.length, 1);
    assert.equal(harness.ipcMain.listenerCount('funds-trace:workbench'), 1);
    assert.equal(harness.state.startupViews[0].messages.some(item => item.channel === 'funds-trace:startup' && item.value === 'ready'), false);
    win.close(); await harness.flush();
    assert.deepEqual(harness.state.errors, []);
    assert.equal(harness.state.backendStops, 1);
    assert.equal(harness.state.quitCount, 1);
    assert.equal(win.businessView.destroyed, true);
    assert.equal(harness.state.startupViews[0].destroyed, true);
    assert.equal(harness.ipcMain.listenerCount('funds-trace:workbench'), 0);
  });
}

test('a live workbench failure still reports its startup error and stops the backend', async () => {
  const harness = mainHarness({ workbenchReady: false }); await harness.flush();
  harness.ready.resolve({ origin, token: 'synthetic-main-only' }); await harness.flush();
  const win = harness.state.windows[0], contents = win.businessView.webContents;
  assert.equal(win.isDestroyed(), false);
  harness.ipcMain.emit('funds-trace:workbench', { sender: contents, senderFrame: contents.mainFrame }, 'failed');
  await harness.flush();
  assert.equal(harness.state.errors.length, 1);
  assert.match(harness.state.errors[0], /无法完成启动/);
  assert.equal(harness.state.backendStops, 1);
  assert.equal(harness.state.quitCount, 1);
  win.close(); await harness.flush();
});

test('Main removes caption shortcuts after native destruction without reading the destroyed window getter', async () => {
  const harness=mainHarness();await harness.flush();
  harness.ready.resolve({origin,token:'synthetic-main-only-token'});await harness.flush();
  const win=harness.state.windows[0],root=win.webContents;
  Object.defineProperty(win,'webContents',{get(){
    if(win.destroyed) throw new Error('Object has been destroyed');
    return root;
  }});
  assert.ok(root.listenerCount('before-input-event')>0);
  assert.doesNotThrow(()=>win.close());
  await harness.flush();
  assert.equal(root.listenerCount('before-input-event'),0);
  assert.equal(win.businessView.destroyed,true);
  assert.equal(harness.state.backendStops,1);
  assert.deepEqual(harness.state.errors,[]);
});

test('a startup failure reports a safe recovery message and stops the owned backend', async () => {
  const harness = mainHarness(); await harness.flush();
  harness.ready.reject(new Error('FundsTrace backend startup timed out')); await harness.flush();
  assert.equal(harness.state.errors.length, 1);
  assert.match(harness.state.errors[0], /启动超时/);
  assert.match(harness.state.errors[0], /重新打开/);
  assert.equal(harness.state.backendStops, 1);
  assert.equal(harness.state.windows[0].businessView.loads.length, 0);
  assert.equal(harness.state.quitCount, 1);
});

test('installed update stops the owned backend before running NSIS and ordinary quit never installs', async () => {
  for (const { update, graceful } of [{ update: false, graceful: true }, { update: true, graceful: true }, { update: true, graceful: false }]) {
    const updater = new EventEmitter(), installed = [], stopped = deferred();
    const info = { product: 'com.eysn.fundstrace', version: '0.1.8', files: [{
      url: 'https://download.analytix.top/releases/fundstrace/windows/0.1.8/FundsTrace-0.1.8-windows-x64-unsigned.exe',
      sha512: Buffer.alloc(64, 1).toString('base64'), size: 160000000,
    }] };
    updater.checkForUpdates = async () => ({ updateInfo: info });
    updater.downloadUpdate = async () => ['main-owned-cache-file'];
    updater.quitAndInstall = (...args) => { installed.push(args); harness.app.quit(); };
    const harness = mainHarness({ updater, stopBackend: async () => { await stopped.promise; return graceful; }, restartResponse: 1 });
    await harness.flush(); harness.ready.resolve({ origin: 'http://127.0.0.1:55123', token: 'synthetic-only-token' }); await harness.flush();
    const sender = harness.state.windows[0].businessView.webContents;
    const event = { sender, senderFrame: sender.mainFrame };
    const root = harness.state.windows[0].webContents;
    assert.equal(await harness.state.updateRequest({ sender: root, senderFrame: root.mainFrame }, 'state'), null);
    assert.equal((await harness.state.updateRequest(event, 'state')).phase, 'available');
    assert.equal((await harness.state.updateRequest(event, 'download')).phase, 'ready');
    assert.ok(harness.state.windows[0].businessView.messages.some(message => message.channel === 'funds-trace:updates' && message.value.phase === 'available'));
    assert.ok(harness.state.windows[0].businessView.messages.some(message => message.channel === 'funds-trace:updates' && message.value.phase === 'ready'));
    assert.ok(harness.state.windows[0].messages.every(message => message.channel === 'funds-trace:appearance'), 'update state never enters the local caption root');
    if (update) await harness.state.updateRequest(event, 'install'); else harness.app.quit();
    await harness.flush(); assert.equal(harness.state.backendStops, 1); assert.deepEqual(installed, []);
    stopped.resolve(); await harness.flush();
    assert.equal(installed.length, update && graceful ? 1 : 0);
    if (update && graceful) assert.deepEqual(installed[0], [true, true]);
    if (update && !graceful) assert.ok(harness.state.errors.some(message => message.includes('本次未启动安装')));
    assert.equal(harness.state.quitCount, 1);
  }
});

test('Main applies saved appearance before startup and system changes never signal workbench readiness', async () => {
  const value = {version:1,theme:'system',accent:'rose',translucency:true};
  const harness = mainHarness({preferenceValues:new Map([['fund_appearance',JSON.stringify(value)]]),workbenchReady:false,completeStartup:false});
  await harness.flush();
  const win=harness.state.windows[0], business=win.businessView, startup=harness.state.startupViews[0];
  assert.equal(win.options.backgroundColor,'#fcfcfb');
  assert.deepEqual(win.options.titleBarOverlay,{color:'#00000000',symbolColor:'#00000000',height:44});
  const initial=JSON.parse(startup.options.webPreferences.additionalArguments[0].split('--funds-appearance=')[1]);
  assert.deepEqual(initial,{...value,theme:'light'});
  harness.nativeTheme.shouldUseDarkColors=true;harness.nativeTheme.emit('updated');
  assert.equal(win.backgroundColor,'#333333');
  assert.deepEqual(win.overlay,{color:'#00000000',symbolColor:'#00000000',height:44});
  assert.equal(startup.messages.at(-1).value.theme,'dark');
  assert.equal(startup.messages.filter(item=>item.channel==='funds-trace:startup'&&item.value==='ready').length,0);
  assert.ok(startup.messages.filter(item=>item.channel!=='funds-trace:startup').every(item=>Object.keys(item.value).sort().join()==='accent,theme,translucency,version'));
  harness.ready.resolve({origin,token:'appearance-synthetic-token'});await harness.flush();
  harness.ipcMain.emit('funds-trace:workbench',{sender:business.webContents,senderFrame:business.webContents.mainFrame},'ready');
  await harness.flush();
  harness.ipcMain.emit('funds-trace:startup',{sender:startup.webContents,senderFrame:startup.webContents.mainFrame},'complete');
  await harness.flush();
  assert.deepEqual(win.overlay,{color:'#333333',symbolColor:'#eeeeee',height:44});
  win.close();await harness.flush();
});

test('F10 retains the application menu and shared workspace navigation preserves the mounted business page', async () => {
  const harness=mainHarness();await harness.flush();harness.ready.resolve({origin,token:'SYN_MAIN_ONLY'});await harness.flush();
  const win=harness.state.windows[0],business=win.businessView;business.canNavigate=true;
  business.webContents.emit('before-input-event',{preventDefault(){}},{type:'keyDown',key:'F10'});
  const menu=harness.state.menuPopups.at(-1);assert.equal(menu.options.window,win);
  const file=menu.template.find(item=>item.label==='文件');
  file.submenu.find(item=>item.label==='案件与导入').click();await harness.flush();
  file.submenu.find(item=>item.label==='资金图谱').click();await harness.flush();
  assert.deepEqual(business.loads,[`${origin}/`]);
  assert.match(business.scripts[0],/nav\.show\('cases'\)/);assert.match(business.scripts[1],/nav\.show\('home'\)/);
  assert.equal(harness.ipcMain.listenerCount('funds-trace:titlebar'),0);win.close();await harness.flush();
});

test('the first Agent composer respects a portaled menu, navigation and the first deliberate Agent press', () => {
  const source = fs.readFileSync(path.join(__dirname, '../../docs/prototypes/agent-workbench/live.js'), 'utf8');
  const guard = source.slice(source.indexOf('let bindingFocus;'), source.indexOf('  const ready ='));
  const owner = new EventTarget(), window = new EventTarget(), embedded = new EventTarget();
  window.parent = { document: owner };
  const root = { inert: false };
  const frame = { contentWindow: embedded, contentDocument: { documentElement: root } };
  owner.body = {}; owner.activeElement = owner.body;
  let hover = '';
  owner.querySelector = selectors => hover && selectors.includes(hover);
  vm.runInNewContext(guard + '\nguardFocus();', { window, frame, AbortController });
  assert.equal(root.inert, false);
  hover = '#flowTableScroll:hover'; owner.dispatchEvent(new Event('pointerover'));
  assert.equal(root.inert, true);
  hover = '';
  for (const selector of ['#editorToolbar','.toolbar-menu','#casesFrame','#analysisFrame','#agentPreviewSplitter']) {
    embedded.dispatchEvent(new Event('pointerover'));
    assert.equal(root.inert, false);
    owner.activeElement = {closest: selectors => selectors.includes(selector)};
    owner.dispatchEvent(new Event('focusin'));
    assert.equal(root.inert, true, selector);
  }
  embedded.dispatchEvent(new Event('pointerdown'));
  assert.equal(root.inert, false);
  owner.dispatchEvent(new Event('focusin'));
  assert.equal(root.inert, false, 'binding guard is retired after explicit interaction');
});

test('synthetic canvas undo can retire an already absent legacy edge preference', async () => {
  const harness = mainHarness({ synthetic: true });
  await harness.flush();
  harness.ready.resolve({ origin, token: 'synthetic-undo' });
  await harness.flush();
  const sender = harness.state.windows[0].businessView.webContents;
  const request = (operation, key, value) => {
    const event = { sender, senderFrame: sender.mainFrame };
    harness.ipcMain.emit('funds-trace:preferences', event, operation, key, value);
    return event.returnValue;
  };
  assert.equal(request('remove', 'fund_edge_label'), true);
  assert.equal(request('set', 'fund_edge_label', 'money'), true);
  assert.equal(request('remove', 'fund_edge_label'), true);
  assert.equal(request('get', 'fund_edge_label'), null);
  assert.equal(request('remove', 'fund_window_state'), null);
  harness.app.quit(); await harness.flush();
});

test('only successful appearance commits broadcast pure snapshots to owned windows and keep geometry private', async () => {
  const values=new Map(),harness=mainHarness({preferenceValues:values});await harness.flush();
  harness.ready.resolve({origin,token:'SYN_MAIN_ONLY_APPEARANCE_TOKEN'});await harness.flush();
  const win=harness.state.windows[0],business=win.businessView.webContents;
  win.businessView.popup({url:`${origin}/analysis?case_id=1`});await harness.flush();
  const second=harness.state.windows[1], frame=business.mainFrame;
  const saved={version:1,theme:'light',accent:'teal',translucency:true}, raw=JSON.stringify(saved);
  function request(operation,key,value,sender=business,senderFrame=frame) {
    let reply;
    const event={sender,senderFrame};
    Object.defineProperty(event,'returnValue',{set(value){reply=value;}});
    harness.ipcMain.emit('funds-trace:preferences',event,operation,key,value);
    assert.equal(event.returnValue,undefined, 'Electron exposes a setter-only synchronous reply');
    return reply;
  }
  const before=[win,second].map(current=>[current.messages.length,current.businessView.messages.length]);
  assert.equal(request('set','fund_appearance',raw,win.webContents,win.webContents.mainFrame),null);
  assert.equal(request('set','fund_appearance',raw,business,{url:frame.url}),null);
  assert.equal(request('set','fund_appearance',JSON.stringify({...saved,token:'SYN'})),false);
  assert.equal(values.has('fund_appearance'),false);
  assert.deepEqual([win,second].map(current=>[current.messages.length,current.businessView.messages.length]),before);
  assert.equal(request('set','fund_appearance',raw),true);
  assert.equal(values.get('fund_appearance'),raw);
  for(const current of [win,second]) {
    assert.ok(current.overlay, 'successful setter-only IPC replies must immediately update the native caption');
    assert.equal(current.overlay.color,'#f4f3ef');assert.equal(current.overlay.symbolColor,'#292825');
    assert.equal(current.backgroundColor,'#fcfcfb');
    assert.equal(current.businessView.backgroundColor,'#fcfcfb');
    const publicValue=current.businessView.messages.filter(item=>item.channel==='funds-trace:appearance').at(-1).value;
    assert.deepEqual(JSON.parse(publicValue.value),saved);assert.equal(publicValue.key,'fund_appearance');
    assert.deepEqual(current.messages.at(-1).value,{...saved,theme:'light'});
  }
  const system={...saved,theme:'system'};
  assert.deepEqual(JSON.parse(request('change-appearance','fund_appearance',{theme:'system'})),system);
  assert.deepEqual(JSON.parse(second.businessView.messages.at(-1).value.value),system);
  harness.nativeTheme.shouldUseDarkColors=true;harness.nativeTheme.emit('updated');
  assert.equal(win.overlay.color,'#333333');assert.equal(second.messages.at(-1).value.theme,'dark');
  assert.equal(JSON.parse(values.get('fund_appearance')).theme,'system');
  assert.equal(request('set','fund_appearance',raw),true);
  assert.equal(win.overlay.color,'#f4f3ef');
  assert.equal(request('remove','fund_appearance'),true);
  assert.equal(values.has('fund_appearance'),false);
  for(const current of [win,second]) {
    assert.equal(current.overlay.color,'#333333');assert.equal(current.overlay.symbolColor,'#eeeeee');
    assert.equal(current.backgroundColor,'#333333');
    assert.equal(current.businessView.backgroundColor,'#333333');
    const publicValue=current.businessView.messages.filter(item=>item.channel==='funds-trace:appearance').at(-1).value;
    assert.deepEqual(JSON.parse(publicValue.value),require('../appearance.cjs').DEFAULT);
    assert.deepEqual(current.messages.at(-1).value,require('../appearance.cjs').DEFAULT);
  }
  assert.equal(request('get','fund_window_state'),null);
  assert.ok(!JSON.stringify([...win.messages,...second.messages]).includes('SYN_MAIN_ONLY_APPEARANCE_TOKEN'));
  second.close();win.close();await harness.flush();
});

test('only the current transfer page can send, with no credential in child environments or synthetic runs', async t => {
  const transfer = require('../file-transfer.cjs'), factory = transfer.createFileTransfer;
  const createHost = transfer.createTransferHost;
  let profileDirectory;
  t.mock.method(transfer, 'createTransferHost', options => {
    profileDirectory = options.profileDirectory;
    return createHost(options);
  });
  const key = 'S'.repeat(43);
  let calls = 0;
  t.mock.method(transfer, 'createFileTransfer', options => factory({ ...options, request: async (_url, init) => {
    calls++;
    if (init.headers.Authorization !== 'Bearer ' + key) throw Error();
    return Response.json({ protocol: 'FTX1', ready: true });
  } }));
  for (const synthetic of [true, false]) {
    const env = { FT_TRANSFER_UPLOAD_KEY: key };
    const h = mainHarness({ synthetic, env });
    assert.ok(!Object.hasOwn(env, 'FT_TRANSFER_UPLOAD_KEY'));
    await h.flush();
    h.ready.resolve({ origin, token: 'SYN-MAIN-ONLY' });
    await h.flush();
    assert.equal(profileDirectory, synthetic ? null : h.app.getPath('userData'));
    const win = h.state.windows[0], sender = win.businessView.webContents;
    const action = h.state.ipcHandlers.get(transfer.CHANNEL);
    const frame = sender.mainFrame, event = { sender, senderFrame: frame };
    const route = origin + '/?case_id=42&page=transfer';
    for (const url of [origin + '/', origin + '/?page=cases', origin + '/analysis?page=transfer',
      origin + '/?page=transfer&page=transfer', 'https://example.invalid/?page=transfer']) {
      frame.url = url;
      assert.equal((await action(event, 'ready')).code, 'DENIED');
      assert.equal((await action(event, 'profile')).code, 'DENIED');
    }
    frame.url = route;
    for (const other of [{ sender, senderFrame: { url: route } },
      { sender: win.webContents, senderFrame: win.webContents.mainFrame }]) {
      assert.equal((await action(other, 'ready')).code, 'DENIED');
      assert.equal((await action(other, 'profile')).code, 'DENIED');
    }
    assert.equal((await action(event, 'ready', { url: 'https://example.invalid/' })).code, 'INVALID');
    assert.equal((await action(event, 'constructor')).code, 'INVALID');
    assert.equal(calls, 0);
    const result = await action(event, 'ready');
    if (synthetic) {
      assert.equal(result.code, 'UNCONFIGURED');
      const refused = await action(event, 'send', { name: 'example.txt', bytes: new ArrayBuffer(8) });
      assert.equal(refused.code, 'UNCONFIGURED');
      assert.equal(refused.safeOffline, true);
      assert.equal(calls, 0);
    } else {
      assert.deepEqual(result, { ok: true });
      assert.equal(calls, 1);
    }
    frame.url = origin + '/?page=home';
    assert.equal((await action(event, 'close')).ok, true);
    h.app.quit(); await h.flush();
    frame.url = route;
    assert.equal((await action(event, 'ready')).code, 'DENIED');
  }
});

test('source-copy IPC accepts only the owned business main frame at the exact backend page', async () => {
  const h = mainHarness(); await h.flush(); h.ready.resolve({origin,token:'SYNTHETIC-MAIN-ONLY'}); await h.flush();
  const win = h.state.windows[0], business = win.businessView.webContents, frame = business.mainFrame;
  const request = h.state.ipcHandlers.get('funds-trace:source-copy'); assert.equal(typeof request, 'function');
  for (const event of [{sender:win.webContents,senderFrame:win.webContents.mainFrame},{sender:business,senderFrame:{url:frame.url}},{sender:{id:999,isDestroyed:()=>false},senderFrame:frame}]) assert.throws(() => request(event,'release',{ticket:'none'}), /不可用/);
  const before = frame.url; frame.url='https://untrusted.example/'; assert.throws(()=>request({sender:business,senderFrame:frame},'release',{ticket:'none'}),/不可用/); frame.url=before;
  await request({sender:business,senderFrame:frame},'release',{ticket:'none'});
  assert.throws(()=>request({sender:business,senderFrame:frame},'execute',{path:'/untrusted'}),/不支持/);
  h.app.quit(); await h.flush(); assert.throws(()=>request({sender:business,senderFrame:frame},'release',{ticket:'none'}),/不可用/);
});

test('model IPC is Main-owned: fixed actions from the business page only, installed builds only, started after the workbench', async () => {
  for (const packaged of [false, true]) {
    let updater;
    if (packaged) {
      updater = new EventEmitter();
      updater.checkForUpdates = async () => ({ updateInfo: { product: 'com.eysn.fundstrace', version: '0.1.7', files: [{
        url: 'https://download.analytix.top/releases/fundstrace/windows/0.1.7/FundsTrace-0.1.7-windows-x64-unsigned.exe',
        sha512: Buffer.alloc(64, 1).toString('base64'), size: 160000000 }] } });
    }
    const local = 'C:\\Users\\SYN\\AppData\\Local';
    const h = mainHarness({ updater, env: { LOCALAPPDATA: local } }); await h.flush();
    assert.equal(h.state.modelOptions, undefined, 'the model service waits for the owned backend');
    h.ready.resolve({ origin, token: 'SYNTHETIC-MAIN-ONLY' }); await h.flush();
    const options = h.state.modelOptions, models = h.state.models;
    assert.equal(options.enabled, packaged, 'source runs never download models');
    assert.equal(options.directory, path.win32.join(local, 'FundsTrace synthetic user', 'models'),
      'Windows keeps models in LocalAppData under the existing user-data folder name, never Roaming');
    assert.equal(typeof options.totalMemory, 'number');
    assert.equal(models.inits, 1, 'background download is considered only after the workbench is ready');
    const win = h.state.windows[0], business = win.businessView.webContents, frame = business.mainFrame;
    const request = h.state.ipcHandlers.get('funds-trace:models');
    for (const event of [{ sender: win.webContents, senderFrame: win.webContents.mainFrame }, { sender: business, senderFrame: { url: frame.url } },
      { sender: { id: 999, isDestroyed: () => false }, senderFrame: frame }]) assert.equal(await request(event, 'start'), null);
    const event = { sender: business, senderFrame: frame };
    for (const action of ['download', 'import-path', '/tmp/model.gguf', 'auto', undefined]) assert.equal(await request(event, action), null);
    assert.deepEqual(models.actions, []);
    assert.equal((await request(event, 'state')).total, 3);
    for (const action of ['start', 'pause', 'import', 'auto-on', 'auto-off']) await request(event, action);
    assert.deepEqual(models.actions.map(item => item.action), ['start', 'pause', 'import', 'auto-on', 'auto-off']);
    assert.equal(models.actions[2].owner, win, 'the native file chooser is parented to the requesting window');
    options.notify({ phase: 'downloading', percent: 1 });
    assert.deepEqual(win.businessView.messages.filter(item => item.channel === 'funds-trace:models').map(item => item.value), [{ phase: 'downloading', percent: 1 }]);
    h.app.quit(); await h.flush();
    assert.equal(models.disposes, 1, 'quitting aborts transfers and records resumable progress');
    assert.equal(await request(event, 'start'), null);
    assert.equal(models.actions.length, 5);
  }
});

test('outside Windows the model directory stays under the FundsTrace user data folder', async () => {
  const h = mainHarness({ platform: 'darwin', env: { LOCALAPPDATA: 'C:\\ignored' } }); await h.flush();
  h.ready.resolve({ origin, token: 'SYNTHETIC-MAIN-ONLY' }); await h.flush();
  assert.equal(h.state.modelOptions.directory, path.join(os.tmpdir(), 'FundsTrace synthetic user', 'models'));
  h.app.quit(); await h.flush();
});

test('revoking the cached release while confirmation is open never authorizes exit or installation', async () => {
  const dialog = deferred(), updater = new EventEmitter(), installed = [];
  const file = { url: 'https://download.analytix.top/releases/fundstrace/windows/0.1.8/FundsTrace-0.1.8-windows-x64-unsigned.exe',
    sha512: Buffer.alloc(64, 1).toString('base64'), size: 160000000 };
  updater.checkForUpdates = async () => ({ updateInfo: { product: 'com.eysn.fundstrace', version: '0.1.8', files: [file] } });
  updater.downloadUpdate = async () => ['main-owned-cache-file'];
  updater.quitAndInstall = () => installed.push(true);
  const harness = mainHarness({ updater, restartResponse: dialog.promise });
  await harness.flush();
  harness.ready.resolve({ origin: 'http://127.0.0.1:55123', token: 'synthetic-only-token' });
  await harness.flush();
  const sender = harness.state.windows[0].businessView.webContents;
  const action = name => harness.state.updateRequest({ sender, senderFrame: sender.mainFrame }, name);
  assert.equal((await action('download')).phase, 'ready');
  const attempt = action('install');
  await harness.flush();
  assert.equal((await action('state')).phase, 'confirming');
  updater.emit('error', new Error('synthetic update failure'));
  dialog.resolve(1);
  assert.equal((await attempt).phase, 'error');
  await harness.flush();
  assert.equal(harness.state.backendStops, 0);
  assert.equal(harness.state.quitCount, 0);
  assert.deepEqual(installed, []);
  harness.app.quit();
  await harness.flush();
  assert.equal(harness.state.backendStops, 1);
  assert.equal(harness.state.quitCount, 1);
  assert.deepEqual(installed, []);
});
