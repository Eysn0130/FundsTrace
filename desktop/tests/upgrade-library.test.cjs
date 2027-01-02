'use strict';
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const { preferenceStore } = require('../preferences.cjs');
const { expectedDefaultCaseSha256, resizePresentationWindow } = require('./installed-presentation-baseline.cjs');
const { fixtureRuns, priorLibrary, restoredExpectation, assertRestored, canvasSnapshot,
  fixtureCsv, verifyCaseNames, verifyFlowSources } = require('./upgrade-data-smoke.cjs');
const { expectedStartupBounds } = require('./installed-startup-journey.cjs');

const hash = value => createHash('sha256').update(value).digest('hex');
const sentinel = 'FundsTrace synthetic installer lifecycle v1\n';

async function synthetic(t) {
  const root = await fs.mkdtemp(path.join(os.tmpdir(), 'fundstrace-upgrade-'));
  t.after(() => fs.rm(root, { recursive:true, force:true }));
  const user = path.join(root, 'FundsTrace'), fixture = path.join(root, 'fixture');
  const prior = path.join(user, 'data'), current = path.join(user, 'data-v2');
  await fs.mkdir(user); await fs.mkdir(fixture);
  await fs.writeFile(path.join(user, 'installer-lifecycle-sentinel.txt'), sentinel);
  await fs.mkdir(prior); await fs.mkdir(path.join(prior, 'uploads'));
  await fs.writeFile(path.join(prior, 'fund.duckdb'), 'closed prior database');
  const sources = [];
  for (const char of ['a', 'b']) {
    const sourceId = char.repeat(32), relative = 'uploads/' + sourceId + '.csv';
    sources.push({ sourceId, relative, sha256:hash(char) });
    await fs.writeFile(path.join(prior, relative), char);
  }
  const bundle = path.join(fixture, 'legacy.fundcase');
  await fs.writeFile(bundle, 'prior package');
  await fs.writeFile(path.join(fixture, 'snapshot.json'), JSON.stringify({ sources, packageSha256:hash('prior package'),
    priorDatabaseSha256:hash('closed prior database') }));
  return { user, prior, current, fixture, bundle, sources };
}

test('the upgrade seeds each real default with its own backend and verifies the prior reader copy separately', async t => {
  const { user, prior, current, fixture } = await synthetic(t);
  assert.deepEqual(fixtureRuns(user, fixture, 'seed'), [{ mode:'seed', fixture, dataDir:prior, prior:true }]);
  assert.deepEqual(fixtureRuns(user, fixture, 'seed-current'), [{ mode:'seed', fixture, dataDir:current }]);
  assert.deepEqual(fixtureRuns(user, fixture, 'verify'), [{ mode:'verify', fixture, dataDir:current }]);
  assert.deepEqual(fixtureRuns(user, fixture, 'verify-upgrade'), [
    { mode:'verify', fixture, dataDir:path.join(fixture, 'prior-copy') },
    { mode:'verify', fixture:path.join(fixture, 'current'), dataDir:current, packageFixture:fixture },
  ]);
  assert.throws(() => fixtureRuns(user, fixture, 'guess'));
});

test('only the closed prior database and its registered originals enter the compatibility copy', async t => {
  const { user, prior, current, fixture, bundle, sources } = await synthetic(t);
  await fs.writeFile(path.join(prior, 'uploads', 'unregistered.csv'), 'excluded');
  await priorLibrary(user, fixture, true);
  await assert.rejects(fs.lstat(current), { code:'ENOENT' });
  const copy = path.join(fixture, 'prior-copy');
  assert.deepEqual((await fs.readdir(copy)).sort(), ['fund.duckdb', 'uploads']);
  assert.deepEqual((await fs.readdir(path.join(copy, 'uploads'))).sort(), sources.map(item => path.basename(item.relative)));
  for (const file of ['fund.duckdb', ...sources.map(item => item.relative)]) {
    assert.deepEqual(await fs.readFile(path.join(copy, file)), await fs.readFile(path.join(prior, file)));
  }
  await fs.writeFile(path.join(copy, 'fund.duckdb'), 'new reader checkpoint');
  await fs.mkdir(current);
  await priorLibrary(user, fixture, false);
  for (const file of [path.join(prior, 'fund.duckdb'), ...sources.map(item => path.join(prior, item.relative)), bundle]) {
    const bytes = await fs.readFile(file);
    await fs.writeFile(file, 'changed');
    await assert.rejects(priorLibrary(user, fixture, false));
    await fs.rm(file);
    await assert.rejects(priorLibrary(user, fixture, false));
    await fs.writeFile(file, bytes);
  }
  await priorLibrary(user, fixture, false);
});

test('an active prior checkpoint, a precreated current library or a source outside uploads fails closed', async t => {
  const { user, prior, current, fixture, sources } = await synthetic(t);
  const wal = path.join(prior, 'fund.duckdb.wal');
  await fs.writeFile(wal, 'active');
  await assert.rejects(priorLibrary(user, fixture, true));
  await fs.rm(wal);
  await fs.mkdir(current);
  await assert.rejects(priorLibrary(user, fixture, true));
  await fs.rmdir(current);
  sources[0].relative = '../unregistered.csv';
  await fs.writeFile(path.join(fixture, 'snapshot.json'), JSON.stringify({ sources, packageSha256:hash('prior package') }));
  await assert.rejects(priorLibrary(user, fixture, true));
  await assert.rejects(fs.lstat(path.join(fixture, 'prior-copy')), { code:'ENOENT' });
});

test('old UI and upgrade first-start require data, never an existing data-v2 or a missing old library', async t => {
  const { user, prior, current } = await synthetic(t);
  const source = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n', '\n');
  const args = source.slice(source.indexOf('function argumentsOf()'), source.indexOf('\nfunction within('));
  const check = source.slice(source.indexOf('async function assertStartupData('), source.indexOf('\nasync function readPresentationPreferences('));
  const parse = extra => vm.runInNewContext(args + '\nargumentsOf()', {
    assert, path, process:{ argv:['node', 'smoke', user, '--report', path.join(user, 'unused.json'), ...extra] },
  });
  const preflight = vm.runInNewContext(check + '\nassertStartupData', { assert, fs, path, SENTINEL:sentinel });
  const cfg = path.join(user, 'config.json');
  const modes = [['--presentation-baseline', cfg], ['--production-update', cfg], ['--upgrade-startup']];
  for (const extra of [...modes, ['--fresh-startup'], ['--startup-close'], ['--update-fixture', cfg]])
    assert.throws(() => parse(['--upgrade-startup', ...extra]));
  const inspect = extra => { const value = parse(extra); return preflight(user, value.freshStartup, value); };
  await fs.writeFile(path.join(user, 'preferences.json'), '{"fund_case":"3"}\n');
  for (const extra of modes) await inspect(extra);
  await assert.rejects(inspect([]));
  await fs.mkdir(current);
  for (const extra of modes) await assert.rejects(inspect(extra));
  await fs.writeFile(path.join(current, 'fund.duckdb'), 'current');
  await inspect([]);
  for (const extra of modes) await assert.rejects(inspect(extra));
  await fs.rm(current, { recursive:true }); await fs.rm(path.join(prior, 'fund.duckdb'));
  for (const extra of modes) await assert.rejects(inspect(extra));
});

test('first current selection changes only fund_case, including the exact original Main window bytes', async t => {
  const { user } = await synthetic(t);
  const file = path.join(user, 'preferences.json');
  const values = { fund_case:'3', fund_edge_type:'polyline', fund_show_ids:'1', fund_show_photos:'0',
    fund_edge_labels:'["money","time","summary","currency"]',
    fund_window_state:JSON.stringify({ bounds:{ x:20, y:10, width:1360, height:725 }, maximized:false }) };
  await fs.writeFile(file, JSON.stringify(values) + '\n');
  const original = await fs.readFile(file), expected = expectedDefaultCaseSha256(original);
  assert.notEqual(expected, hash(original));
  const store = preferenceStore(user);
  assert.equal(store.setItem('fund_case', '1'), true);
  const updated = await fs.readFile(file);
  assert.equal(hash(updated), expected);
  assert.throws(() => expectedDefaultCaseSha256(updated));
  assert.notEqual(hash(updated.toString().trimEnd()), expected);
  for (const key of Object.keys(values))
    assert.notEqual(hash(JSON.stringify({ ...values, fund_case:'1', [key]:'changed' }) + '\n'), expected);
});

test('both old UI journeys require the selected populated case, and only the new UI accepts its default', async () => {
  const source = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n', '\n');
  const prior = 'SYN prior compatibility populated case';
  const run = async (name, id, selected, saved, cases) => {
    const start = source.indexOf("await check('" + name + "', async () => {");
    assert.ok(start >= 0);
    const code = source.slice(start).match(/^[\s\S]+?\n +\}\);/)[0];
    const context = { state:{ caseId:id, cases }, document:{querySelector:() => ({value:selected})},
      window:{FundsDesktopPreferences:{getItem:key => key === 'fund_case' ? saved : null}} };
    await vm.runInNewContext('(async () => {' + code + '})()', {
      assert, COMPATIBILITY_CASES:[prior], check:(_, action) => action(),
      evaluate:expression => vm.runInNewContext(expression, context),
    });
  };
  await run('priorCaseSelected', 3, '3', '3', [{ id:3, name:prior }]);
  await assert.rejects(run('priorCaseSelected', 1, '1', '1', [{ id:1, name:'默认案件' }]));
  await assert.rejects(run('priorCaseSelected', 3, '3', '1', [{ id:3, name:prior }]));
  await run('defaultCaseSelected', 1, '1', '1');
  for (const values of [[3,'3','3'], [1,'1','3'], [1,'3','1']]) await assert.rejects(run('defaultCaseSelected', ...values));
});

test('a racing automatic relaunch may create its default without replacing the closed prior library', async t => {
  const { user, prior, current, fixture } = await synthetic(t);
  await fs.mkdir(current);
  const file = path.join(current, 'fund.duckdb');
  await fs.writeFile(file, 'independent current library');
  await assert.rejects(priorLibrary(user, fixture, true));
  await priorLibrary(user, fixture, true, true);
  await priorLibrary(user, fixture, false);
  assert.equal(await fs.readFile(file, 'utf8'), 'independent current library');
  await fs.writeFile(path.join(prior, 'fund.duckdb'), 'late installer write');
  await assert.rejects(priorLibrary(user, fixture, false));
});

test('both first starts wait for the actual workspace and reject failed starts, exits and leaked backends', async () => {
  const source = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n', '\n');
  const start = source.indexOf("  if (config.freshStartup) {\n    await check('authenticatedWorkspaceLoaded'");
  const end = source.indexOf('  if (config.presentationBaseline) {', start);
  assert.ok(start > 0 && end > start);
  for (const upgradeStartup of [true,false]) {
    for (const fault of ['none','no-entry','covered','failed','wrong-page','wrong-case','unusable','exit','backend']) {
      const events = { 'workbench-ready':3 };
      const primary = { done:false, startupEvents:events, child:{ pid:123 } };
      let polls = 0, closed = false, released = false, inspected = false;
      const report = { checks:{} };
      const context = { assert, primary, report, config:{freshStartup:true,upgradeStartup}, path,
        page:{origin:'http://127.0.0.1',targetId:'workspace'}, startupTarget:url => url === 'startup',
        businessOrigin:url => url, errorCount:0, instrumentationFailed:false,
        check:async (_, run) => run(), bounded:promise => promise,
        process:{env:{APPDATA:'synthetic'}}, AbortSignal,
        fs:{stat:async file => {
          if (file.endsWith('license.dat')) throw Object.assign(Error('absent'),{code:'ENOENT'});
          return {isFile:() => true};
        }},
        until:async run => {
          for (let step=0;step<5;step++) {
            polls++;
            if (polls === 2 && fault !== 'no-entry') {
              if (fault !== 'failed') Object.assign(events, {'session-bound':4,'input-ready':5});
              events.entered = 6;
            }
            if (await run()) return true;
          }
          throw Error('not ready');
        },
        cdp:{ send:async () => ({ targetInfos:[
          { type:'page',targetId:fault === 'wrong-page' ? 'other':'workspace',url:'http://127.0.0.1' },
          ...((polls < 3 || fault === 'covered') ? [{type:'page',url:'startup'}] : []),
        ] }) },
        evaluate:async expression => {
          if (expression.includes('getAttribute')) return fault !== 'unusable';
          if (expression.includes('fund_case')) return fault !== 'wrong-case';
          return true;
        },
        clickElement:async () => { assert.ok(polls >= 3); inspected = true; },
        fetch:async () => ({status:403,arrayBuffer:async () => null}),
        observeInstalledBackend:async () => async () => {
          if (fault === 'backend') throw Error('still running');
          released = true;
        },
        nativeStartupWindow:async () => {
          assert.ok(inspected && events.entered);
          closed = true;
          primary.exited = Promise.resolve({code:fault === 'exit' ? 1:0,signal:null});
          return { status:'passed',interaction:{CloseButtonClicked:true,WindowClosedObserved:true} };
        },
      };
      // Compile with the same realm as the mocked process exit record.
      const run = vm.compileFunction('return (async () => {' + source.slice(start,end) + '})()',Object.keys(context));
      if (fault === 'none') await run(...Object.values(context));
      else await assert.rejects(run(...Object.values(context)), undefined, fault);
      assert.equal(closed, ['none','exit','backend'].includes(fault), fault);
      assert.equal(released, fault === 'none', fault);
      assert.equal(report.status === 'passed', fault === 'none', fault);
    }
  }
});

test('both automatic relaunches gate normal close on the same bound workbench and zero exits', async () => {
  for (const file of ['test-windows-updater.ps1','test-windows-installer.ps1']) {
    const script = await fs.readFile(path.resolve(__dirname,'../../scripts',file),'utf8');
    const ready = script.indexOf('Wait-UpdatedWorkspace $Relaunched');
    const close = script.indexOf('$Relaunched.CloseMainWindow()',ready);
    const exited = script.indexOf('$Relaunched.WaitForExit(30000)',close);
    const verified = script.indexOf('Assert-UpdatedExit $Relaunched $UpdatedBackend',exited);
    assert.ok(ready > 0 && close > ready && exited > close && verified > exited);
    assert.ok(script.indexOf('.processExitedZero = $true',verified) > verified);
    assert.ok(script.indexOf('.backendReleased = $true',verified) > verified);
  }
});

test('private relaunch failures reach the existing installer diagnostic without changing successful evidence', async () => {
  const read = async file => (await fs.readFile(path.resolve(__dirname, file), 'utf8')).replaceAll('\r\n','\n');
  const wrapper = await read('../../scripts/test-windows-updater.ps1');
  const parent = await read('../../scripts/test-windows-installer.ps1');
  const helper = await read('installed-update-relaunch.ps1');
  const failing = wrapper.indexOf('\n} catch {\n    $Failed = $true');
  assert.ok(failing > 0);
  assert.equal(wrapper.slice(0, failing).includes('failureDetail'), false);
  assert.ok(wrapper.slice(failing).includes("$Report['failureDetail'] = Get-UpdatedWorkspaceFailure $WorkspaceProbe"));
  assert.ok(parent.includes("@('failureDetail', 'step')") && parent.includes("@('failureDetail', 'kind')"));
  assert.ok(wrapper.includes("Wait-UpdatedWorkspace $Relaunched $InstallRoot $UserRoot $ExpectedCaseId 'SYN prior installer lifecycle case' -Probe $WorkspaceProbe"));
  assert.ok(helper.includes('[DateTime]::UtcNow.AddSeconds(600)'));
  assert.ok(helper.includes("throw 'Updated workspace did not become usable.'"));
  // Every polling and terminal check must have a name the parent can carry.
  const steps = [...helper.matchAll(/\$Probe\.step = '([^']+)'/g)].map(match => match[1]);
  const list = helper.match(/\$AllowedSteps = @\(([\s\S]*?)\n    \)/);
  assert.ok(list);
  const allowed = [...list[1].matchAll(/'([^']+)'/g)].map(match => match[1]);
  assert.deepEqual(new Set(steps), new Set(allowed));
  for (const step of allowed) assert.match(step, /^[a-z0-9-]{1,40}$/);
  for (const required of ['window-response','startup-curtain','selector-present','case-value','case-selection',
    'frame-or-tab','tab-invoke','editor-present','editor-focusable','selector-focus','curtain-clear',
    'element-unavailable','saved-case-id','backend-count','backend-identity']) assert.ok(allowed.includes(required), required);
});

test('offline PowerShell exercises relaunch readiness, refusals and redacted failure reports',
  { skip:process.platform !== 'win32' }, () => {
    const result = spawnSync('pwsh.exe', ['-NoLogo','-NoProfile','-NonInteractive','-File',
      path.join(__dirname,'installed-update-relaunch-controls.ps1')], { encoding:'utf8',timeout:30000 });
    assert.equal(result.status,0,result.stderr);
    assert.equal(result.stdout.trim(),'RELAUNCH_CONTROLS_PASSED');
  });

test('PowerShell rejects a nonzero updated Main, failed or surviving owned backend, or a replacement child',
  { skip:process.platform !== 'win32' }, () => {
    const result = spawnSync('pwsh.exe',['-NoProfile','-NonInteractive','-Command',`
      $ErrorActionPreference = 'Stop'
      Set-StrictMode -Version Latest
      . ./installed-update-relaunch.ps1
      function Get-UpdatedBackend { if ($Replacement) { 1 } }
      foreach ($Failure in @('none','main','backend','timeout','replacement')) {
        $Replacement = $Failure -eq 'replacement'
        $Client = [pscustomobject]@{ Id=1; HasExited=$true; ExitCode=[int]($Failure -eq 'main') }
        $Child = [pscustomobject]@{ ExitCode=[int]($Failure -eq 'backend') }
        $Child | Add-Member ScriptMethod WaitForExit { $Failure -ne 'timeout' }
        $Accepted = $true
        try { Assert-UpdatedExit $Client $Child 'synthetic' } catch { $Accepted = $false }
        if ($Accepted -ne ($Failure -eq 'none')) { throw 'Incorrect exit decision.' }
      }
    `],{ cwd:__dirname,encoding:'utf8',timeout:15000 });
    assert.equal(result.status,0,result.stderr);
  });

test('private update reads the resized prior window, with no permission to restore it', async () => {
  const source = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n', '\n');
  const preflight = source.slice(source.indexOf('    if (!value.freshStartup && !value.updateFixture'),
    source.indexOf('    // Synthetic test data: long current-client'));
  for (const [width, height, resized] of [[1920,1040,1360],[1024,728,1024]]) {
    const raw = JSON.stringify({ bounds:{ x:0, y:0, width:resized, height:725 }, maximized:false });
    const native = { workArea:{width,height}, scaleFactor:1 };
    assert.notEqual(expectedStartupBounds(native).height, 725);
    for (const updateFixture of [true,false]) {
      const prefs = await vm.runInNewContext('(async () => { let presentationPreferences;\n' + preflight +
        '\nreturn presentationPreferences; })()', { value:{updateFixture}, userRoot:'SYN',
        readPresentationPreferences:async () => ({ saved:{fund_window_state:raw} }) });
      const expected = expectedStartupBounds(native, prefs.saved.fund_window_state);
      assert.deepEqual([expected.source,expected.width,expected.height], ['saved',resized,725]);
      assert.equal(!!prefs.restore, !updateFixture);
    }
  }
  assert.match(source, /if \(presentationPreferences\?\.restore\) \{\s*try \{\s*await restorePresentationPreferences/);
});

test('ordinary startup must move a real edge even when the prior resize was restored exactly', async () => {
  const app = await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8');
  const start = app.indexOf('    const initial = await nativeStartupWindow(', app.indexOf("await check('installedPresentationUserResize'"));
  const end = app.indexOf('    await evaluate(', start);
  assert.ok(start > 0 && end > start);
  const run = vm.compileFunction('return (async () => {' + app.slice(start, end) + 'return resized; })()',
    ['nativeStartupWindow', 'resizePresentationWindow', 'config', 'primary']);
  for (const [width, height, scale, freshWidth, freshHeight] of [
    [1920,1040,1,1440,810], [1024,728,1,1024,720], [1536,832,1.25,1365,768], [1440,860,1.5,1376,774],
  ]) {
    const rect = (w, h) => ({ x:0, y:0, width:Math.round(w * scale), height:Math.round(h * scale) });
    const native = client => {
      const min = rect(Math.min(1280, width), 720);
      return { status:'passed', processBound:true, normalizationAvailable:true, scaleFactor:scale,
        workArea:rect(width,height), client, electronWindow:client, electronMinTrack:min,
        frameInsets:{left:8,right:8,top:0,bottom:8}, minTrack:{width:min.width+16,height:min.height+8},
        window:{x:-8,y:0,width:client.width+16,height:client.height+8} };
    };
    for (const initial of [rect(freshWidth,freshHeight), rect(Math.min(1360,width),725)]) {
      const observe = async (_, __, action) => {
        if (!action) return native(initial);
        assert.equal(action.action, 'UserResize');
        const next = rect(action.widthDip, action.heightDip), before = native(initial);
        for (const key of ['width','height']) {
          assert.ok(Number.isInteger(action[key+'Dip']));
          assert.ok(next[key] >= before.electronMinTrack[key] && next[key] <= before.workArea[key]);
        }
        const moved = next.width !== initial.width || next.height !== initial.height;
        return { ...native(next), interaction:{source:'SendInput-native-resize-edge',userResizeObserved:moved} };
      };
      const after = await run(observe, resizePresentationWindow, {}, {child:{}});
      assert.notDeepEqual(after.client, initial);
      await assert.rejects(run(async (...args) => ({ ...await observe(...args), client:initial }),
        resizePresentationWindow, {}, {child:{}}), /RESIZE_NOT_OBSERVED/);
    }
  }
});

test('reentering any seeded case by name must select the original ID even after other cases are added', async t => {
  const ready = { origin:'http://synthetic.invalid', token:'synthetic' };
  const stored = { emptyCaseId:'3', original:{ caseId:'4' }, isolated:{ caseId:'5' } };
  const items = [
    { id:'5', name:'SYN prior compatibility isolated case' },
    { id:'3', name:'SYN prior installer lifecycle case' },
    { id:'4', name:'SYN prior compatibility populated case' },
    { id:'8', name:'SYN prior compatibility populated case(导入1)' },
  ];
  t.mock.method(globalThis, 'fetch', async url => {
    assert.equal(url, ready.origin + '/api/v1/cases');
    return Response.json({ items });
  });
  await verifyCaseNames(ready, stored);
  for (const other of items.slice(0, 2)) {
    [items[2].name, other.name] = [other.name, items[2].name];
    await assert.rejects(verifyCaseNames(ready, stored), { code:'ERR_ASSERTION' });
    [items[2].name, other.name] = [other.name, items[2].name];
  }
  items.push({ id:'6', name:items[2].name });
  await assert.rejects(verifyCaseNames(ready, stored), { code:'ERR_ASSERTION' });
});

test('the installed renderer freezes the selected workbench before update and reads the same current fixture on reopen', async () => {
  const app = (await fs.readFile(path.join(__dirname, 'installed-app-smoke.cjs'), 'utf8')).replaceAll('\r\n','\n');
  const start = app.indexOf('async function checkWorkbench('), end = app.indexOf('\n}', start);
  assert.ok(start > 0 && end > start);
  const save = app.indexOf('await checkWorkbench(config, true)');
  assert.ok(app.indexOf('await runInstalledGraphJourney(') < save && save < app.indexOf('await runInstalledUpdateJourney('));
  assert.ok(app.indexOf('await checkWorkbench(config, false)') > app.indexOf('const restarted = boot('));
  const origin = 'http://synthetic.invalid', root = path.resolve('temporary lifecycle');
  for (const accountRole of ['main','standard-user','fresh-standard-user']) {
    const state = {caseId:7, canvasId:4, caseGeneration:3, canvasGeneration:5};
    const context = vm.createContext({state, location:{origin}, performance:{timeOrigin:40},
      fetch:async (route, options) => {
        assert.equal(options.mode, 'same-origin');
        assert.equal(options.redirect, 'error');
        if (route === '/api/v1/cases') return Response.json({items:[]});
        if (route.endsWith('/file')) return new Response(fixtureCsv());
        return new Response('', {status:409});
      }});
    const evaluate = expression => vm.runInContext(expression, context);
    let freeze = true, switchBack = false;
    const workbenchCheckpoint = async ({read}, data, fixture, binding) => {
      assert.equal(data, path.join(root,'FundsTrace','data-v2'));
      assert.equal(fixture, path.join(root,'upgrade-fixture', accountRole === 'fresh-standard-user' ? '' : 'current'));
      assert.deepEqual(binding && [binding.caseId, binding.canvasId], freeze ? ['7','4'] : undefined);
      assert.deepEqual(await (await read('/api/v1/cases')).json(), {items:[]});
      assert.deepEqual(Buffer.from(await (await read('/api/v1/cases/7/sources/fixture/file')).arrayBuffer()), fixtureCsv());
      await assert.rejects(read('/api/stale'), /WORKBENCH_READ/);
      if (switchBack) state.caseGeneration++;
    };
    const run = vm.runInNewContext('(' + app.slice(start,end+2) + ')', {assert, path, Response,
      report:{lifecycle:{accountRole}}, process:{env:{APPDATA:root}}, page:{origin}, evaluate, workbenchCheckpoint});
    const config = {installRoot:path.join(root, 'app')};
    await run(config, freeze);
    freeze = false;
    await run(config, freeze);
    switchBack = true;
    await assert.rejects(run(config, freeze), {code:'ERR_ASSERTION'});
  }
});

test('public source readback follows the new IDs but requires each original record and physical CSV row', async t => {
  let answers;
  const ready = { origin:'http://synthetic.invalid', token:'synthetic' };
  t.mock.method(globalThis, 'fetch', async url => {
    assert.ok(answers.has(url), url);
    const body = answers.get(url);
    return body === null ? new Response(null, { status:404 }) : Response.json(body);
  });
  for (const [caseId, origin, isolated] of [['3','upload',false], ['4','upload',true], ['9','package',false]]) {
    const sourceId = caseId.repeat(32), sha256 = hash(fixtureCsv(isolated)), batchId = '53';
    const amounts = isolated ? ['777.77'] : ['9999999999999999.99','0.01','0.02','20.10','30.20'];
    const rows = amounts.map((amount, i) => {
      const from = 'ABC'[i % 3], to = 'BCA'[i % 3];
      return { id:String(7+i), case_id:caseId, batch_id:batchId,
        trade_no:isolated ? 'SYN-UP-OTHER1' : 'SYN-UP-' + (i+1), trade_time:`2026-01-01 10:0${i}:00`,
        payer_name:'合成兼容' + '甲乙丙'[i % 3], payer_account:'SYN-UP-' + from,
        payee_name:'合成兼容' + '乙丙甲'[i % 3], payee_account:'SYN-UP-' + to,
        summary:isolated ? 'SYN isolated only' : 'SYN prior compatibility leg ' + (i+1),
        amount, balance:i ? null : '-0.01', currency:i<3?'CNY':'USD' };
    });
    const base = ready.origin + '/api/v1/cases/' + caseId;
    const routes = rows.map(row => base + '/flows/' + row.id + '/sources');
    const profile = 'funds-trace-table-v69', filename = 'synthetic-prior-compatibility.csv';
    const member = { member_path:'table.csv', role:'table', sha256, size_bytes:fixtureCsv(isolated).length,
      encoding:'utf-8-sig', row_count:rows.length };
    const details = i => ({ sheet:'', source_row:String(i+2),
      source_field_evidence:JSON.stringify([{field:'trade_no', role:'trade_no', column:'交易流水号',
        column_index:1, raw:rows[i].trade_no}]),
      source_time_evidence:JSON.stringify({policy:'source-time-roles-v1', ordinary_time_role:'transaction', values:[
        {role:'transaction', column:'交易时间', column_index:2, raw:rows[i].trade_time,
          wall_clock:rows[i].trade_time, basis:'source_wall_clock', offset:null, utc:null},
      ]}),
    });
    const run = async (change, changeReport, changeSession) => {
      answers = new Map(rows.map((row, i) => [routes[i], { case_id:caseId, flow_id:row.id, total:1,
        items:[{ source_id:sourceId, origin, source_available:origin==='upload', sha256, disposition:'imported',
          row_kind:'table_record', parser_version:profile, sheet:'', filename, size_bytes:member.size_bytes,
          record_details:details(i),
          source_row:i+1, member_path:'table.csv', member_row:i+2, observation_flow_id:row.id,
          observation_amount:row.amount, observation_balance:row.balance, observation_currency:row.currency }] }]));
      const item = answers.get(routes[isolated ? 0 : 1]);
      change?.(item, item.items[0]);
      const report = { case_id:caseId, source_id:sourceId, source_available:origin==='upload', source_files:'not_included',
        sha256, profile, filename, members:[{ ...member }], items:rows.map((row, i) => ({
          record_no:i+1, flow_id:row.id, member_path:'table.csv', source_row:i+2, disposition:'imported',
          record_key:hash(JSON.stringify(['funds-trace-table-v5','table.csv',sha256,i+2])), details:details(i),
        })) };
      changeReport?.(report, report.items.at(-1));
      answers.set(base + '/sources/' + sourceId + '/report', changeReport === null ? null : report);
      const sessions = { case_id:caseId, items:origin==='upload' ? [{
        case_id:caseId, import_id:sourceId, surface:'v1', stage:'done', source_state:'retained',
        filename, source_available:true, result:{ batch_id:batchId, source_id:sourceId,
          table_summary:{ profile, members:[{ ...member }] } },
      }] : [] };
      changeSession?.(sessions, sessions.items[0]);
      answers.set(base + '/imports?import_id=' + sourceId, sessions);
      return verifyFlowSources(ready, { caseId, rows }, origin, isolated ? 'isolated' : 'original');
    };
    assert.deepEqual(await run(), { caseId, sourceId, batchId, sha256 });
    for (const [key, changes] of [
      ['source_field_evidence', [{raw:isolated ? 'SYN-UP-1' : 'SYN-UP-OTHER1'}, {field:'summary'}, {role:'summary'},
        {column_index:2}, {column:'交易时间'}]],
      ['source_time_evidence', [{raw:'2026-01-01 09:00:00'}, {wall_clock:'2026-01-01 09:00:00'},
        {column_index:1}, {role:'posting'}, {column:'交易流水号'}]],
    ]) {
      for (const change of [...changes, null]) {
        const corrupt = details => {
          if (!change) return delete details[key];
          const parsed = JSON.parse(details[key]);
          Object.assign(Array.isArray(parsed) ? parsed[0] : parsed.values[0], change);
          details[key] = JSON.stringify(parsed);
        };
        await assert.rejects(run((_, link) => corrupt(link.record_details)), {code:'ERR_ASSERTION'});
        await assert.rejects(run(undefined, (_, record) => corrupt(record.details)), {code:'ERR_ASSERTION'});
      }
    }
    for (const change of [
      item => { item.total = 0; item.items = []; }, item => { item.case_id = '1'; },
      (_, link) => { link.source_row = 999; }, (_, link) => { link.member_row = link.source_row; },
      (_, link) => { link.row_kind = 'csv_record'; }, (_, link) => { link.parser_version = 'funds-trace-table-v70'; },
      (_, link) => { link.record_details.sheet = 'other'; }, (_, link) => { link.size_bytes++; },
      (_, link) => { link.observation_flow_id = '2'; }, (_, link) => { link.sha256 = 'e'.repeat(64); },
      (_, link) => { link.observation_amount = '900.01'; }, (_, link) => { link.observation_currency = 'USD'; },
      (_, link) => { link.source_available = !link.source_available; }, (_, link) => { link.disposition = 'duplicate'; },
    ]) await assert.rejects(run(change), { code:'ERR_ASSERTION' });
    for (const change of [
      null, report => { report.case_id = '1'; }, report => { report.source_id = 'f'.repeat(32); },
      report => { report.profile = 'funds-trace-table-v70'; }, report => { report.members[0].row_count++; },
      report => { report.members[0].sha256 = 'b'.repeat(64); }, report => { report.items.pop(); },
      (_, record) => { record.source_row--; }, (_, record) => { record.record_no++; },
      (_, record) => { record.member_path = 'other.csv'; }, (_, record) => { record.flow_id = '2'; },
      (_, record) => { record.record_key = 'c'.repeat(64); }, (_, record) => { record.disposition = 'removed'; },
    ]) await assert.rejects(run(undefined, change), { code:'ERR_ASSERTION' });
    if (origin === 'upload') {
      for (const change of [
        sessions => { sessions.items = []; }, (_, session) => { session.source_state = 'cleaned'; },
        (_, session) => { session.stage = 'error'; }, (_, session) => { session.result.batch_id = '2'; },
        (_, session) => { session.result.source_id = 'e'.repeat(32); },
        (_, session) => { session.result.table_summary.profile = 'funds-trace-table-v70'; },
        (_, session) => { session.result.table_summary.members = []; },
      ]) await assert.rejects(run(undefined, undefined, change), { code:'ERR_ASSERTION' });
    } else {
      await assert.rejects(run(undefined, undefined, sessions => { sessions.items.push({}); }), { code:'ERR_ASSERTION' });
    }
    if (!isolated) {
      await assert.rejects(run((_, link) => { link.source_id = 'f'.repeat(32); }), { code:'ERR_ASSERTION' });
      rows[1].batch_id = '7';
      await assert.rejects(run(), { code:'ERR_ASSERTION' });
    }
  }
});

test('each old package restores its own flows, batch, tracking and both same-name canvases', () => {
  const amounts = ['9999999999999999.99','0.01','0.02','20.10','30.20'];
  const rows = amounts.map((amount, i) => ({ id:String(i+1), case_id:'3', batch_id:'7', trade_no:'SYN-UP-' + (i+1),
    trade_time:`2026-01-01 10:0${i}:00`, amount, currency:i<3?'CNY':'USD' }));
  const ids = ['1','2','3'];
  const prior = { caseId:'3', rows, mains:[{account:'A'}], identities:[{account:'A',id_no:'000'}],
    stats:{case_id:'3',flows:5,accounts:3,batches:1,import_coverage:{unresolved_records:0},amount_totals:[{currency:'CNY',amount:'10000000000000000.02'},
      {currency:'USD',amount:'50.30'}]}, defaultTrackedIds:ids,
    canvases:[{ id:'2', name:'SYN prior compatibility saved canvas', trackedIds:ids, snapshot:canvasSnapshot(rows) }] };
  const expected = restoredExpectation(prior,{caseId:'8',canvases:[{id:'4'}],stats:{analysis_revision:'a'.repeat(32)}},'5');
  const actual = structuredClone(expected);
  Object.assign(actual.stats, {currency_counts:[{currency:'CNY',count:3},{currency:'USD',count:2}],
    tmin:'2026-01-01 10:00:00',tmax:'2026-01-01 10:04:00',time_basis:'unqualified',undecided_groups:[],
    certainty:{state:'settled',confirmed:{cnt:5,amount_totals:[{currency:'CNY',count:3,amount:'10000000000000000.02'},
      {currency:'USD',count:2,amount:'50.30'}]},open:{cnt:0,amount_totals:[]}}});
  for (const row of actual.rows) { row.id = '9'+row.id; row.batch_id='42'; }
  actual.defaultTrackedIds = ids.map(id => '9'+id);
  for (const canvas of actual.canvases) {
    canvas.trackedIds = ids.map(id => '9'+id);
    for (const edge of canvas.snapshot.edges) edge.data.ids = edge.data.ids.map(id => '9'+id);
  }
  assertRestored(actual,expected);
  for (const change of [
    item => { item.rows[1].amount = '900.01'; }, // keep aggregate totals unchanged
    item => { item.stats.analysis_revision = 'b'.repeat(32); }, item => { item.stats.import_coverage.unresolved_records++; },
    item => { item.stats.currency_counts[1].count = 3; }, item => { item.stats.tmax = '2026-01-01 10:02:00'; },
    item => { item.rows[0].case_id = '3'; }, item => { item.rows[2].batch_id = '99'; },
    item => { item.rows[1].currency = 'USD'; }, item => { item.defaultTrackedIds.pop(); },
    item => { item.canvases[0].trackedIds.pop(); }, item => { item.canvases[1].snapshot.edges[1].data.ids = ['91']; },
    item => { item.canvases[0].id = '9'; }, item => { item.canvases.pop(); },
    item => { item.mains = []; }, item => { item.identities = []; },
  ]) {
    const damaged = structuredClone(actual);
    change(damaged);
    assert.throws(() => assertRestored(damaged,expected));
  }
});

test('the installer binds the checkpoint before confirmation and verifies both libraries through uninstall', async () => {
  const script = (await fs.readFile(path.resolve(__dirname, '../../scripts/test-windows-installer.ps1'), 'utf8')).replaceAll('\r\n', '\n');
  const ordered = (...steps) => {
    let offset = 0;
    for (const step of steps) {
      const index = script.indexOf(step, offset);
      assert.ok(index >= 0, step);
      offset = index + step.length;
    }
  };
  assert.doesNotMatch(script, /New-Item[^\n]*-Path \$DataDirectory\b/);
  ordered("$PriorDirectory = Join-Path $UserRoot 'data'", "if ($FreshInstallOnly) { 'seed-current' } else { 'seed' }",
    'Assert-PriorCheckpoint $PriorSnapshot.priorDatabaseSha256', "'--presentation-baseline'", "'priorPresentationCleanExit'",
    'Assert-PriorCheckpoint $PriorPresentation.priorCheckpointSha256', "'--production-update'",
    'Assert-PriorCheckpoint $UpdateReport.priorCheckpointSha256', "Invoke-Compatibility 'freeze-relaunch'",
    'Assert-PriorCheckpoint $UpdateReport.priorCheckpointSha256', "$Stage = 'productionUpdateAutoRelaunch'",
    'Wait-UpdatedWorkspace', '$Relaunched.CloseMainWindow()', 'Assert-UpdatedExit',
    "Invoke-Compatibility 'freeze-prior'", "Invoke-Nsis 'upgrade'", "'--upgrade-startup'",
    "Invoke-Compatibility 'check-prior'", '$PreferenceSha256 = $PriorPresentationBaseline.expectedDefaultCaseSha256',
    'Assert-PresentationPreferences', "Invoke-Compatibility 'seed-current' $CurrentFixture",
    '$UpgradedData = Invoke-Compatibility $VerifyMode', "Invoke-Nsis 'reinstall'", "Invoke-Compatibility 'check-prior'",
    '$ReinstalledData = Invoke-Compatibility $VerifyMode', '$AfterUpdate = Invoke-Compatibility $VerifyMode',
    'Invoke-Uninstall', '-cne $UninstallDatabaseSha256', "Join-Path $CurrentFixture 'snapshot.json'",
    "Invoke-Compatibility 'check-prior'", "'copy'", '$PythonEnvironment.FUND_DATA_DIR = $PriorDirectory',
    "Join-Path $UpgradeFixture 'snapshot.json'", "$Report.checks.priorLibraryRetained = 'passed'");
});
