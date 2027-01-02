'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { spawn, spawnSync } = require('node:child_process');
const { once } = require('node:events');

const desktop = path.resolve(__dirname, '..');
const installer = fs.readFileSync(path.join(desktop, 'installer.nsh'), 'utf8').replace(/\r\n/g, '\n');
const helper = path.join(desktop, 'installer-processes.ps1');
const processes = fs.readFileSync(helper, 'utf8');
const templates = path.join(desktop, 'node_modules/app-builder-lib/templates/nsis');

test('Windows app, installer and uninstaller use the same brand icon for FundsTrace and Issuer', () => {
  const icon = path.join(desktop, 'assets/icon.ico');
  for (const builder of [require('../electron-builder.cjs'), require('../issuer/electron-builder.cjs')]) {
    assert.equal(builder.win.icon, icon);
    assert.equal(builder.nsis.installerIcon, icon);
    assert.equal(builder.nsis.uninstallerIcon, icon);
    assert.equal(builder.win.signExecutable, false);
    assert.notEqual(builder.win.signAndEditExecutable, false, 'unsigned apps still need embedded icon editing');
  }
});

test('installer keeps FundsTrace identity, per-user scope, case data, and license distribution', () => {
  const builder = require('../electron-builder.cjs');
  assert.equal(builder.appId, 'com.eysn.fundstrace');
  assert.equal(builder.productName, 'FundsTrace');
  assert.equal(builder.nsis.guid, undefined, 'retain the GUID derived from the existing appId');
  assert.equal(builder.nsis.oneClick, false);
  assert.equal(builder.nsis.perMachine, false);
  assert.equal(builder.nsis.allowElevation, false);
  assert.equal(builder.nsis.deleteAppDataOnUninstall, false);
  assert.equal(builder.nsis.include, path.join(desktop, 'installer.nsh'));
  assert.deepEqual(builder.extraResources.find(item => item.to === 'licenses/Analytix-Apache-2.0.txt'),
    { from: path.join(desktop, 'licenses/Apache-2.0.txt'), to: 'licenses/Analytix-Apache-2.0.txt' });
  assert.match(installer, /ReadRegStr \$FundsTraceInstalledVersion HKCU "\$\{UNINSTALL_REGISTRY_KEY\}" DisplayVersion/);
  assert.match(installer, /!macro customInstallMode\s+StrCpy \$isForceCurrentInstall "1"/);
  for (const hook of ['customInit', 'customUnInit']) {
    const body = installer.split(`!macro ${hook}\n`)[1].split('!macroend')[0];
    assert.match(body, /\$\{isForAllUsers\}[\s\S]*SetErrorLevel 2[\s\S]*Quit/);
    assert.match(body, /!insertmacro setInstallModePerUser/);
  }
});

test('installed electron-builder hooks gate replacement and both uninstall entry paths', () => {
  // Verify the pinned template contract: a hook name alone cannot prove wiring.
  assert.equal(require('app-builder-lib/package.json').version, '26.15.3');
  const check = fs.readFileSync(path.join(templates, 'include/allowOnlyOneInstallerInstance.nsh'), 'utf8');
  assert.match(check, /!ifmacrodef customCheckAppRunning\s+!insertmacro customCheckAppRunning\s+!else/);
  const install = fs.readFileSync(path.join(templates, 'installSection.nsh'), 'utf8');
  assert.ok(install.indexOf('!insertmacro CHECK_APP_RUNNING') < install.indexOf('!insertmacro uninstallOldVersion'));
  const uninstall = fs.readFileSync(path.join(templates, 'uninstaller.nsh'), 'utf8');
  assert.match(uninstall, /Function un\.checkAppRunning\s+!insertmacro CHECK_APP_RUNNING/);
  assert.match(uninstall, /\$\{If\} \$\{Silent\}\s+call un\.checkAppRunning/);
  assert.match(uninstall, /Section "un\.\$\{UNINSTALL_SECTION_NAME\}"[\s\S]*call un\.checkAppRunning[\s\S]*RMDir \/r \$INSTDIR/);
  assert.match(installer, /ReadRegStr \$0 HKCU "\$\{INSTALL_REGISTRY_KEY\}" InstallLocation/,
    'check the old location before invoking even a historical uninstaller');
  assert.match(installer, /IfFileExists "\$WINDIR\\Sysnative\\WindowsPowerShell\\v1\.0\\powershell\.exe"/,
    'a 32-bit NSIS host must use native PowerShell to inspect the x64 Electron path');
  assert.match(installer, /\$\{if\} \$\{Silent\}[\s\S]*SetErrorLevel 2\s+Quit/);
  assert.match(installer, /MessageBox MB_RETRYCANCEL[^\n]+IDRETRY FundsTraceCheckInstallDirectory/);
});

test('per-user traces are removed by a real uninstall and kept by the uninstaller an update runs', () => {
  assert.equal(require('app-builder-lib/package.json').version, '26.15.3');
  const util = fs.readFileSync(path.join(templates, 'include/installUtil.nsh'), 'utf8');
  assert.match(util, /\$\{if\} \$\{isDeleteAppData\}\s+StrCpy \$0 "\$0 --delete-app-data"\s+\$\{else\}[\s\S]*?StrCpy \$0 "\$0 --updated"/);
  const uninstall = fs.readFileSync(path.join(templates, 'uninstaller.nsh'), 'utf8');
  assert.match(uninstall, /Section "un\.\$\{UNINSTALL_SECTION_NAME\}"[\s\S]*!ifmacrodef customUnInstall\s+!insertmacro customUnInstall[\s\S]*!ifmacrodef customRemoveFiles/);
  const body = installer.split('!macro customUnInstall\n')[1].split('!macroend')[0];
  const guarded = body.split('${ifNot} ${isUpdated}')[1].split('${endIf}')[0];
  for (const call of ['DeleteRegValue HKCU "Software\\Microsoft\\Windows\\Windows Error Reporting\\ExcludedApplications" "funds-trace-llama-server.exe"',
    'userenv::DeleteAppContainerProfile(w "FundsTrace.BackgroundReview")',
    'wer::WerRemoveExcludedApplication(w "fundstrace-review-node.exe", i 0)']) {
    assert.ok(guarded.includes(call), call);
    assert.equal(body.split(call).length, 2, call);
  }
});

test('a failed old uninstaller ends a silent install with an error instead of an unseen dialog', () => {
  const util = fs.readFileSync(path.join(templates, 'include/installUtil.nsh'), 'utf8');
  const handler = util.split('Function handleUninstallResult')[1].split('FunctionEnd')[0];
  // The template's own failure dialog has no /SD default; the hook must replace it for the shell context.
  assert.match(handler, /"\$rootKey_uninstallResult" == "SHELL_CONTEXT"\s+!ifmacrodef customUnInstallCheck\s+!insertmacro customUnInstallCheck\s+Return/);
  assert.match(handler, /MessageBox MB_OK\|MB_ICONEXCLAMATION "\$\(uninstallFailed\): \$R0"\n/);
  const hook = installer.split('!macro customUnInstallCheck\n')[1].split('!macroend')[0];
  assert.match(hook, /\$\{elseif\} \$R0 != 0[\s\S]*\$\{ifNot\} \$\{Silent\}\s+MessageBox[^\n]+\n\s+\$\{endif\}\s+SetErrorLevel 2\s+Quit/);
  assert.doesNotMatch(hook.split('${ifNot} ${Silent}')[0], /MessageBox/);
});

test('old files move aside entry by entry on update and are deleted without the MAX_PATH limit', () => {
  const uninstall = fs.readFileSync(path.join(templates, 'uninstaller.nsh'), 'utf8');
  assert.match(uninstall, /!ifmacrodef customRemoveFiles\s+!insertmacro customRemoveFiles\s+!else/);
  const hook = installer.split('!macro customRemoveFiles\n')[1].split('!macroend')[0];
  const [before, updated] = hook.split('${if} ${isUpdated}');
  assert.match(before, /^\s*SetOutPath \$TEMP/, 'leave the installation directory before moving it');
  assert.match(before, /StrCpy \$R1 "\$INSTDIR\\\.removing"/, 'stage inside the installation: its working-directory handle does not block');
  // The installation folder itself is never renamed: the installer and the app may hold it as current directory.
  assert.doesNotMatch(hook, /Rename "\$INSTDIR" /);
  assert.match(updated, /\$\{andIf\} \$R5 != "\.removing"\s+\$\{andIf\} \$R5 != "\$\{UNINSTALL_FILENAME\}"/,
    'the running uninstaller and the staging folder stay put');
  const [move, rollback] = updated.split('${if} $R4 != ""');
  assert.match(move, /Rename "\$INSTDIR\\\$R3" "\$R1\\\$R3"\s+\$\{if\} \$\{Errors\}\s+StrCpy \$R4 \$R3/);
  assert.match(rollback, /Rename "\$R1\\\$R3" "\$INSTDIR\\\$R3"[\s\S]*RMDir \$R1\s+Abort/, 'a busy file puts back what moved');
  assert.match(rollback, /RMDir \/r \$R1\s+(;[^\n]*\n\s+)*Delete "\$INSTDIR\\\$\{UNINSTALL_FILENAME\}"\s+RMDir \$INSTDIR\s+\$\{else\}/,
    'an update into another folder leaves no old uninstaller behind');
  assert.equal((hook.match(/rd \/s \/q "\\\\\?\\\$(R1|INSTDIR)"/g) || []).length, 3);
  assert.doesNotMatch(hook, /atomicRMDir/);
});

test('process gate requires a directory boundary and requests normal closure without name killing', () => {
  assert.match(processes, /\$prefix = \$root \+ \[System\.IO\.Path\]::DirectorySeparatorChar/);
  assert.match(processes, /\.StartsWith\(\$prefix, \[System\.StringComparison\]::OrdinalIgnoreCase\)/);
  assert.match(processes, /\$application\.CloseMainWindow\(\)/);
  assert.match(processes, /\$application\.Path, \$appPath/);
  assert.match(processes, /ProcessId -eq \$InstallerProcessId/);
  assert.doesNotMatch(installer + processes, /Stop-Process|taskkill|nsProcess::_KillProcess|\.Kill\(/i);
  assert.doesNotMatch(processes, /Get-Process\s+-Name/i);
});

const powershell = process.platform === 'win32'
  ? path.join(process.env.SystemRoot || 'C:\\Windows', 'System32/WindowsPowerShell/v1.0/powershell.exe')
  : null;

function checkDirectory(directory, excludedPid = process.pid, rejectInstallerInInstallDirectory = false) {
  const result = spawnSync(powershell, ['-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
    '-File', helper, '-TimeoutSeconds', '0', ...(rejectInstallerInInstallDirectory ? ['-RejectInstallerInInstallDirectory'] : [])], {
    env: { ...process.env, FUNDS_TRACE_INSTALLER_APP_ROOT: directory, FUNDS_TRACE_INSTALLER_SELF_PID: String(excludedPid) },
    encoding: 'utf8', timeout: 60000, windowsHide: true
  });
  assert.equal(Boolean(result.error), false,
    `PowerShell check did not complete: code=${result.error?.code || 'unknown'}; signal=${result.signal || 'none'}`);
  return result;
}

test('Windows process gate treats an unreadable possible FundsTrace path as check failure without guessing ownership', { skip: !powershell }, t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'FundsTrace unreadable gate '));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  // Replace only WMI enumeration. Run the actual installer helper, including
  // its failure exit code, with fixed synthetic process records and no real PID.
  // `looks`: how many enumerations still list the records before they are gone.
  function inspect(records, { looks = 1000, seconds = 0 } = {}) {
    const command = `$global:looks = ${looks}; function Get-CimInstance { [CmdletBinding()] param([string]$ClassName) if ($global:looks-- -gt 0) { ConvertFrom-Json $env:FUNDS_TRACE_TEST_PROCESSES } }; & $env:FUNDS_TRACE_TEST_HELPER -InstallDirectory $env:FUNDS_TRACE_TEST_ROOT -InstallerProcessId 123 -TimeoutSeconds ${seconds}; exit $LASTEXITCODE`;
    const result = spawnSync(powershell, ['-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command], {
      env: { ...process.env, FUNDS_TRACE_TEST_HELPER: helper, FUNDS_TRACE_TEST_ROOT: directory, FUNDS_TRACE_TEST_PROCESSES: JSON.stringify(records) },
      encoding: 'utf8', timeout: 60000, windowsHide: true,
    });
    assert.equal(Boolean(result.error), false,
      `PowerShell check did not complete: code=${result.error?.code || 'unknown'}; signal=${result.signal || 'none'}`);
    return result;
  }
  for (const name of ['FundsTrace.exe', 'funds-trace-backend.exe', 'funds-trace-llama-server.exe', 'FUNDSTRACE.EXE']) {
    const result = inspect([{ ProcessId: 456, Name: name, ExecutablePath: null }]);
    assert.equal(result.status, 3, result.stderr || result.stdout);
    assert.match(result.stdout, /process state could not be checked/);
    // Windows lists a process without its path while it ends: look again, and go on once it is gone.
    const ended = inspect([{ ProcessId: 456, Name: name, ExecutablePath: null }], { looks: 3, seconds: 20 });
    assert.equal(ended.status, 0, ended.stderr || ended.stdout);
  }
  for (const records of [
    [{ ProcessId: 456, Name: 'unrelated.exe', ExecutablePath: null }],
    [{ ProcessId: 123, Name: 'FundsTrace.exe', ExecutablePath: null }],
    [{ ProcessId: 456, Name: 'FundsTrace.exe', ExecutablePath: path.join(`${directory}-other`, 'FundsTrace.exe') }],
  ]) {
    const result = inspect(records);
    assert.equal(result.status, 0, result.stderr || result.stdout);
  }
});

test('Windows process gate rejects unsafe roots and allows an idle Unicode/space directory', { skip: !powershell }, t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'FundsTrace 安装 gate '));
  t.after(() => fs.rmSync(directory, { recursive: true, force: true }));
  for (const root of ['', 'relative', path.parse(directory).root]) {
    const result = checkDirectory(root);
    assert.equal(result.status, 3, result.stderr || result.stdout);
  }
  const result = checkDirectory(directory);
  assert.equal(result.status, 0, result.stderr || result.stdout);
});

test('Windows installer gate rejects an installer executable inside the installation while the uninstaller keeps its PID exemption', { skip: !powershell }, async t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'FundsTrace installer location '));
  const executable = path.join(directory, 'setup.exe');
  fs.copyFileSync(process.execPath, executable);
  const child = spawn(executable, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore', windowsHide: true });
  t.after(async () => {
    if (child.pid && child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit'); child.kill(); await exited;
    }
    fs.rmSync(directory, { recursive: true, force: true });
  });
  await once(child, 'spawn');
  const installerCheck = checkDirectory(directory, child.pid, true);
  assert.equal(installerCheck.status, 2, installerCheck.stderr || installerCheck.stdout);
  assert.match(installerCheck.stdout, /Move the installer EXE outside the installation directory/);
  assert.equal(child.exitCode, null, 'reject the location without terminating the installer');
  assert.equal(checkDirectory(directory, child.pid).status, 0, 'an in-place uninstaller remains exempt by its own PID');
});

test('Windows process gate scopes exact directories, waits for owned executables, and never terminates them', { skip: !powershell }, async t => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'FundsTrace 进程 gate '));
  const root = path.join(directory, 'FundsTrace');
  const adjacent = `${root}-unrelated`;
  fs.mkdirSync(root); fs.mkdirSync(adjacent);
  const children = [];
  t.after(async () => {
    for (const child of children) if (child.pid && child.exitCode === null && child.signalCode === null) {
      const exited = once(child, 'exit'); child.kill(); await exited;
    }
    fs.rmSync(directory, { recursive: true, force: true });
  });
  async function startIn(folder, filename) {
    const executable = path.join(folder, filename);
    fs.copyFileSync(process.execPath, executable);
    const child = spawn(executable, ['-e', 'setInterval(() => {}, 1000)'], { stdio: 'ignore', windowsHide: true });
    children.push(child);
    await once(child, 'spawn');
    return child;
  }
  const unrelated = await startIn(adjacent, 'FundsTrace.exe');
  assert.equal(checkDirectory(root).status, 0, 'an adjacent prefix is outside the installation');
  assert.equal(unrelated.exitCode, null);

  for (const filename of ['FundsTrace.exe', 'funds-trace-backend.exe', 'funds-trace-llama-server.exe']) {
    const child = await startIn(root, filename);
    const busy = checkDirectory(root);
    assert.equal(busy.status, 2, busy.stderr || busy.stdout);
    assert.equal(child.exitCode, null, 'a process without a closeable window must stay alive');
    assert.equal(checkDirectory(root, child.pid).status, 0, 'exclude only the installer PID');
    const exited = once(child, 'exit'); child.kill(); await exited;
  }
  assert.equal(checkDirectory(root).status, 0);
  assert.equal(unrelated.exitCode, null);
});

test('a real uninstall removes the unpacked runtime trees beside the models, past MAX_PATH, and an update keeps them', () => {
  const hook = installer.split('!macro customUnInstall\n')[1].split('!macroend')[0];
  const [, real] = hook.split('${ifNot} ${isUpdated}');
  assert.match(real, /rd \/s \/q "\\\\\?\\\$LOCALAPPDATA\\FundsTrace\\r"/);
  assert.doesNotMatch(hook, /FundsTrace\\models/, 'downloaded models stay');
});
