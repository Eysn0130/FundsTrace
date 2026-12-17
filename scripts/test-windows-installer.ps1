#Requires -Version 7.0
param(
    [Parameter(Mandatory = $true)][string]$InstallerPath,
    [Parameter(Mandatory = $true)][string]$ReportPath,
    [string]$CiTemporaryRoot,
    [string]$PriorVersion = '',
    [string]$NextInstaller,
    [string]$NextUnpacked,
    [string]$TrustedCertificateFixture,
    [switch]$PublishedInAppUpdate,
    # The prior release updates itself to this candidate from the private HTTPS fixture, then the candidate to the next one.
    [switch]$PrivateInAppUpdate,
    [switch]$FreshInstallOnly,
    [switch]$PreflightOnly,
    [string]$TestRun = $env:GITHUB_RUN_ID,
    [string]$TestAttempt = $env:GITHUB_RUN_ATTEMPT,
    [string]$TestCommit = $env:GITHUB_SHA
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Set-StrictMode -Version Latest
# This is a destructive test of a disposable hosted user's own installation only.
# Reject local/other-platform invocation before writing reports, downloading or inspecting user state.
if (-not [System.Runtime.InteropServices.RuntimeInformation]::IsOSPlatform([System.Runtime.InteropServices.OSPlatform]::Windows) -or
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() -ne 'X64' -or
    $env:GITHUB_ACTIONS -cne 'true') {
    [Console]::Error.WriteLine('Installer lifecycle requires native Windows x64 GitHub Actions.')
    exit 1
}

if ($FreshInstallOnly -and ($PublishedInAppUpdate -or $NextInstaller -or $NextUnpacked -or $TrustedCertificateFixture)) {
    throw 'Fresh installation cannot be combined with an update journey.'
}
if ($PrivateInAppUpdate -and ($PublishedInAppUpdate -or -not $CiTemporaryRoot -or -not $NextInstaller -or -not $NextUnpacked -or -not $TrustedCertificateFixture)) {
    throw 'The private in-app update needs its own account, the next installer and the certificate fixture.'
}

$ProjectRoot = Split-Path -Parent $PSScriptRoot
# Existing appId com.eysn.fundstrace, UUIDv5 in electron-builder's unchanged namespace.
$InstallKey = 'Software\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0'
$UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0'
$SentinelContent = "FundsTrace synthetic installer lifecycle v1`n"
$Stage = 'inputPaths'
$script:NativeStep = $null
# Strict mode: the failure report reads this even when no native program has run yet.
$script:NativeDiagnostic = $null
$Report = [ordered]@{
    schemaVersion = 1; status = 'running'; priorVersion = $null; currentVersion = $null; failedCheck = $null
    upgradeBaseline = $null; priorInstallerSha256 = $null; priorInstallerBytes = $null
    currentInstallerSha256 = $null; currentInstallerBytes = $null
    failureType = $null; failureId = $null; failedNativeStep = $null; nativeErrorCode = $null
    helperFailedCheck = $null; helperFailedStep = $null; helperFailureKind = $null; helperFailedLine = $null; failureReason = $null; nativeDiagnostic = $null; agentHostStarts = @(); agentHostStartsNote = $null
    checks = [ordered]@{
        upgradeBaseline = 'not-run'; ciFreshUser = 'not-run'; priorInstallerDigest = 'not-run'; priorInstalled = 'not-run'
        syntheticDataSeeded = 'not-run'; priorCaseDataWrittenByInstalledBackend = 'not-run'
        presentationPreferencesSeeded = 'not-run'; obsoleteInstalledFileRemoved = 'not-run'
        upgradedSameIdentity = 'not-run'; installedResourceIntegrity = 'not-run'
        installedExecutableIcons = 'not-run'; installedShortcutIcons = 'not-run'
        upgradedPresentationPreferences = 'not-run'
        upgradedExistingCaseData = 'not-run'; legacyCasePackageCompatible = 'not-run'
        upgradedAnalysisAndAtomicCanvas = 'not-run'
        sameVersionReinstalled = 'not-run'; runningAppReplacedInOneRun = 'not-run'; reinstalledResourceIntegrity = 'not-run'
        reinstalledDataFilesUnchanged = 'not-run'; reinstalledExistingCaseData = 'not-run'
        reinstalledPresentationPreferences = 'not-run'
        installedBackendWithoutActivation = 'not-run'; installedBackendAuthentication = 'not-run'
        syntheticCaseCreatedAndReopened = 'not-run'; eofShutdown = 'not-run'
        installedApplicationStarted = 'not-run'; installedApplicationSingleInstance = 'not-run'
        installedApplicationNormalClose = 'not-run'
        installedApplicationStartupClose = 'not-run'
        installedGraphJourney = 'not-run'
        installedImportRecovery = 'not-run'
        reviewTracesKeptOnUpdate = 'not-run'; reviewTracesRemoved = 'not-run'
        uninstallRegistrationRemoved = 'not-run'; installedExecutableRemoved = 'not-run'
        syntheticDataRetained = 'not-run'; presentationPreferencesRetained = 'not-run'; cleanup = 'not-run'
    }
    limits = [ordered]@{ gui = $false; importRecovery = $false }
}
if ($FreshInstallOnly) {
    $Report.mode = 'fresh'; $Report.fixtureOrigin = 'current-seeded'
    foreach ($Name in @('priorInstallerDigest', 'priorInstalled', 'obsoleteInstalledFileRemoved',
        'priorCaseDataWrittenByInstalledBackend', 'upgradedSameIdentity', 'upgradedPresentationPreferences',
        'upgradedExistingCaseData', 'legacyCasePackageCompatible', 'upgradedAnalysisAndAtomicCanvas')) {
        $Report.checks.Remove($Name)
    }
    foreach ($Name in @('freshInstalled', 'freshStartup', 'frozenBackendFormats',
        'currentCaseDataWrittenByInstalledBackend', 'currentPresentationPreferences', 'currentSeededCaseData',
        'currentPackageCompatible', 'currentAnalysisAndAtomicCanvas')) { $Report.checks[$Name] = 'not-run' }
}
# Capture only the first normal client's bounded preferences, and verify the same
# raw bytes immediately before the explicit five-key fixture merge.
$FreshPreferenceEvidenceCode = @'
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {createHash} = require('node:crypto');
const [mode, file, expectedJson] = process.argv.slice(1);
assert.ok(mode === 'capture' || mode === 'verify');
const stat = fs.lstatSync(file);
assert.ok(stat.isFile() && !stat.isSymbolicLink() && stat.size > 0 && stat.size <= 16384);
const raw = fs.readFileSync(file);
assert.equal(raw.length, stat.size);
const preferences = JSON.parse(raw.toString('utf8'));
assert.ok(preferences && typeof preferences === 'object' && !Array.isArray(preferences));
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const evidence = {base64:raw.toString('base64'), sha256:sha256(raw), bytes:raw.length};
if (mode === 'verify') {
  const expected = JSON.parse(expectedJson);
  assert.equal(typeof expected.base64, 'string');
  assert.ok(expected.base64.length > 0 && expected.base64.length <= 21848);
  assert.ok(typeof expected.sha256 === 'string' && /^[a-f0-9]{64}$/.test(expected.sha256));
  assert.ok(Number.isSafeInteger(expected.bytes) && expected.bytes > 0 && expected.bytes <= 16384);
  const decoded = Buffer.from(expected.base64, 'base64');
  assert.equal(decoded.toString('base64'), expected.base64);
  assert.equal(decoded.length, expected.bytes);
  assert.equal(sha256(decoded), expected.sha256);
  assert.deepEqual(raw, decoded);
}
process.stdout.write(JSON.stringify(evidence));
'@
$OwnUserData = $false
$OwnTemporary = $false
$MayHaveInstalled = $false
$ReportReady = $false
$Failed = $false
$TemporaryRoot = $null
$ReviewSid = $null
$InstallRoot = $null
$UserRoot = $null
$script:TimedOutProcesses = [System.Collections.Generic.List[System.Diagnostics.Process]]::new()

function Get-Sha256([string]$File) {
    (Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Get-InstallRecords {
    foreach ($View in @([Microsoft.Win32.RegistryView]::Registry64, [Microsoft.Win32.RegistryView]::Registry32)) {
        $Base = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::CurrentUser, $View)
        $Install = $null; $Uninstall = $null
        try {
            $Install = $Base.OpenSubKey($InstallKey, $false)
            $Uninstall = $Base.OpenSubKey($UninstallKey, $false)
            [pscustomobject]@{
                HasInstall = $null -ne $Install; HasUninstall = $null -ne $Uninstall
                Location = $(if ($null -ne $Install) { [string]$Install.GetValue('InstallLocation', '') } else { '' })
                Version = $(if ($null -ne $Uninstall) { [string]$Uninstall.GetValue('DisplayVersion', '') } else { '' })
                Name = $(if ($null -ne $Uninstall) { [string]$Uninstall.GetValue('DisplayName', '') } else { '' })
            }
        } finally {
            if ($null -ne $Install) { $Install.Dispose() }
            if ($null -ne $Uninstall) { $Uninstall.Dispose() }
            $Base.Dispose()
        }
    }
}
function Assert-Installed([string]$Version) {
    $Found = $false
    foreach ($Record in @(Get-InstallRecords)) {
        if (-not $Record.HasInstall -and -not $Record.HasUninstall) { continue }
        if (-not $Record.HasInstall -or -not $Record.HasUninstall) { throw 'INSTALL_REGISTRY_PAIR_MISSING' }
        # electron-builder 26.15.3 defaults UNINSTALL_DISPLAY_NAME to productName + version.
        if ($Record.Name -cne "FundsTrace $Version") { throw 'INSTALL_DISPLAY_NAME_MISMATCH' }
        if ($Record.Version -cne $Version) { throw 'INSTALL_VERSION_MISMATCH' }
        if ([System.IO.Path]::GetFullPath($Record.Location).TrimEnd('\') -ine $InstallRoot.TrimEnd('\')) {
            throw 'INSTALL_LOCATION_MISMATCH'
        }
        $Found = $true
    }
    if (-not $Found -or -not (Test-Path -LiteralPath (Join-Path $InstallRoot 'FundsTrace.exe') -PathType Leaf)) {
        throw 'Installed application is missing.'
    }
}
function Test-Removed {
    $Registered = @(@(Get-InstallRecords) | Where-Object { $_.HasInstall -or $_.HasUninstall }).Count -gt 0
    return -not $Registered -and -not (Test-Path -LiteralPath (Join-Path $InstallRoot 'FundsTrace.exe'))
}
function Wait-Removed {
    $Deadline = [DateTime]::UtcNow.AddSeconds(60)
    do {
        if (Test-Removed) { return }
        Start-Sleep -Milliseconds 500
    } while ([DateTime]::UtcNow -lt $Deadline)
    throw 'Uninstall did not remove the application and registration.'
}
function Get-SafeIconFailure([string]$Text) {
    $Unavailable = [ordered]@{ kind = 'brand-icon'; status = 'diagnostic-unavailable' }
    if (-not $Text -or $Text.Length -gt 65536) { return $Unavailable }
    try { $Icon = ConvertFrom-Json -InputObject $Text -AsHashtable -Depth 12 -ErrorAction Stop }
    catch { return $Unavailable }
    $AllowedStages = @('ciPlatform', 'inputBinding', 'nativeIconReader', 'shortcutReader', 'desktopShortcut', 'startMenuShortcut')
    if ($Icon -isnot [Collections.IDictionary] -or
        ($Icon['schemaVersion'] -isnot [int] -and $Icon['schemaVersion'] -isnot [long]) -or
        $Icon['schemaVersion'] -ne 1 -or $Icon['status'] -isnot [string] -or $Icon['status'] -cne 'failed' -or
        $Icon['failedCheck'] -isnot [string] -or $AllowedStages -cnotcontains $Icon['failedCheck'] -or
        ($Icon.Contains('mode') -and ($Icon['mode'] -isnot [string] -or $Icon['mode'] -cne 'shortcuts'))) { return $Unavailable }
    $Safe = [ordered]@{
        kind = 'brand-icon'; schemaVersion = 1; status = 'failed'; failedCheck = [string]$Icon['failedCheck']
        failureCode = 'UNCLASSIFIED'; checks = [ordered]@{}; iconComparisons = @()
    }
    $AllowedCodes = @(
        'UNCLASSIFIED', 'INVALID_PATH', 'MISSING_CANDIDATE_INPUT', 'ICON_INFO_FAILED', 'ICON_BITMAP_FAILED',
        'ICON_DIMENSIONS_INVALID', 'ICON_DC_FAILED', 'ICON_DIB_FAILED', 'ICON_SELECT_FAILED', 'ICON_DRAW_FAILED',
        'ICON_FLUSH_FAILED', 'EXPECTED_ICON_LOAD_FAILED', 'SHORTCUT_ICON_FAILED', 'SHORTCUT_DIRECTORY_UNAVAILABLE',
        'SHORTCUT_MISSING', 'SHORTCUT_TARGET_MISMATCH', 'SHORTCUT_ICON_LOCATION_MISMATCH', 'SHORTCUT_ICON_PIXEL_MISMATCH'
    )
    if ($Icon.Contains('failureCode') -and $Icon['failureCode'] -is [string] -and $AllowedCodes -ccontains $Icon['failureCode']) {
        $Safe.failureCode = [string]$Icon['failureCode']
    }
    if ($Icon.Contains('checks') -and $Icon['checks'] -is [Collections.IDictionary]) {
        foreach ($Name in @('inputBinding', 'nativeIconReader', 'desktopShortcut', 'startMenuShortcut')) {
            if ($Icon['checks'].Contains($Name) -and $Icon['checks'][$Name] -is [string] -and
                @('not-run', 'passed', 'failed') -ccontains $Icon['checks'][$Name]) {
                $Safe.checks[$Name] = [string]$Icon['checks'][$Name]
            }
        }
    }
    if ($Icon.Contains('pathBindings') -and $Icon['pathBindings'] -is [Collections.IDictionary]) {
        $Bindings = [ordered]@{}
        foreach ($Name in @('desktopShortcut', 'startMenuShortcut')) {
            if (-not $Icon['pathBindings'].Contains($Name) -or
                $Icon['pathBindings'][$Name] -isnot [Collections.IDictionary]) { continue }
            $Binding = $Icon['pathBindings'][$Name]; $SafeBinding = [ordered]@{}; $Malformed = $false
            foreach ($Field in @('targetTextMatch', 'targetFileMatch', 'iconLocationTextMatch', 'iconLocationFileMatch')) {
                if ($Binding.Contains($Field)) {
                    if ($Binding[$Field] -isnot [bool]) { $Malformed = $true; break }
                    $SafeBinding[$Field] = [bool]$Binding[$Field]
                }
            }
            if (-not $Malformed -and $SafeBinding.Count -gt 0) { $Bindings[$Name] = $SafeBinding }
        }
        if ($Bindings.Count -gt 0) { $Safe.pathBindings = $Bindings }
    }
    $Sources = @('desktopShortcut/shell-small', 'desktopShortcut/shell-large', 'startMenuShortcut/shell-small', 'startMenuShortcut/shell-large')
    if ($Icon.Contains('iconComparisons') -and $Icon['iconComparisons'] -is [Array] -and $Icon['iconComparisons'].Count -le 4) {
        foreach ($Frame in $Icon['iconComparisons']) {
            if ($Frame -isnot [Collections.IDictionary] -or $Frame['Source'] -isnot [string] -or $Sources -cnotcontains $Frame['Source'] -or
                ($Frame['Width'] -isnot [int] -and $Frame['Width'] -isnot [long]) -or
                ($Frame['Height'] -isnot [int] -and $Frame['Height'] -isnot [long]) -or
                $Frame['Width'] -lt 1 -or $Frame['Width'] -gt 1024 -or $Frame['Height'] -lt 1 -or $Frame['Height'] -gt 1024 -or
                $Frame['Matched'] -isnot [bool] -or $Frame['ActualSha256'] -isnot [string] -or $Frame['ExpectedSha256'] -isnot [string] -or
                $Frame['ActualSha256'] -cnotmatch '\A[a-f0-9]{64}\z' -or $Frame['ExpectedSha256'] -cnotmatch '\A[a-f0-9]{64}\z') { continue }
            $Safe.iconComparisons += [ordered]@{
                Source = [string]$Frame['Source']; Width = [int]$Frame['Width']; Height = [int]$Frame['Height']; Matched = [bool]$Frame['Matched']
                ActualSha256 = [string]$Frame['ActualSha256']; ExpectedSha256 = [string]$Frame['ExpectedSha256']
            }
        }
    }
    return $Safe
}
function Invoke-Native {
    param([string]$FileName, [string[]]$Arguments = @(), [string]$RawArguments = '',
        [hashtable]$Environment = @{}, [int]$TimeoutSeconds = 180, [switch]$CaptureIconFailure,
        [string]$WorkingDirectory = $ProjectRoot)
    $script:NativeStep = 'configure'
    $script:NativeDiagnostic = $null
    $Start = [System.Diagnostics.ProcessStartInfo]::new()
    $Start.FileName = $FileName; $Start.WorkingDirectory = $WorkingDirectory
    $Start.UseShellExecute = $false; $Start.CreateNoWindow = $true
    $Start.RedirectStandardOutput = $true; $Start.RedirectStandardError = $true
    if ($RawArguments) { $Start.Arguments = $RawArguments }
    else { foreach ($Argument in $Arguments) { $Start.ArgumentList.Add($Argument) } }
    $script:NativeStep = 'environment'
    foreach ($Name in @($Start.Environment.Keys)) {
        if ($Name.StartsWith('FUND_', [StringComparison]::OrdinalIgnoreCase) -or
            $Name.StartsWith('FUNDS_TRACE_', [StringComparison]::OrdinalIgnoreCase) -or
            $Name.StartsWith('PYTHON', [StringComparison]::OrdinalIgnoreCase)) { [void]$Start.Environment.Remove($Name) }
    }
    foreach ($Name in $Environment.Keys) { $Start.Environment[$Name] = [string]$Environment[$Name] }
    $Process = [System.Diagnostics.Process]::new(); $Process.StartInfo = $Start
    $TimedOut = $false
    try {
        $script:NativeStep = 'start'
        if (-not $Process.Start()) { throw 'Native process could not start.' }
        $Output = $Process.StandardOutput.ReadToEndAsync()
        $Errors = $Process.StandardError.ReadToEndAsync()
        $script:NativeStep = 'wait'
        if (-not $Process.WaitForExit($TimeoutSeconds * 1000)) {
            $TimedOut = $true
            $script:TimedOutProcesses.Add($Process)
            # Do not kill an installer or discover processes by executable name.
            [void]$Process.CloseMainWindow()
            throw 'Native process timed out.'
        }
        $Process.WaitForExit()
        $Text = $Output.GetAwaiter().GetResult()
        $ErrorText = $Errors.GetAwaiter().GetResult()
        $script:NativeStep = 'exit'
        if ($Process.ExitCode -ne 0) {
            if ($CaptureIconFailure) {
                # Child output is untrusted: retain only fixed icon schema fields,
                # never raw stdout/stderr, exception messages or filesystem paths.
                $script:NativeDiagnostic = Get-SafeIconFailure $Text
            } elseif ($ErrorText -cmatch '\ARetention check failed at ([a-z-]{1,40})\.\r?\n\z') {
                $script:NativeDiagnostic = "retention:$($Matches[1])"
            } elseif ($ErrorText -cmatch '\AUpgrade data smoke failed at ([A-Za-z]{1,80}) line ([0-9]{1,5})\.\r?\n\z') {
                $script:NativeDiagnostic = "upgrade-data:$($Matches[1]):$($Matches[2])"
            }
            throw 'Native process failed.'
        }
        $script:NativeStep = $null
        return $Text
    } finally { if (-not $TimedOut) { $Process.Dispose() } }
}
function Invoke-Nsis([string]$Label, [string]$FileName, [string]$RawArguments, [string]$WorkingDirectory = $ProjectRoot) {
    # 0.2.x installs, upgrades and reinstalls write ~44k files (the Harness runtime): about 4 minutes on the
    # GitHub Windows machines. Print each measured duration (no paths or data).
    $Watch = [Diagnostics.Stopwatch]::StartNew()
    try { [void](Invoke-Native -FileName $FileName -RawArguments $RawArguments -TimeoutSeconds 600 -WorkingDirectory $WorkingDirectory) }
    finally { Write-Host ("NSIS {0}: {1:N1} s" -f $Label, $Watch.Elapsed.TotalSeconds) }
    Assert-NoStaging
}
function Assert-NoStaging {
    # An update moves the old entries into this folder and deletes it; it must never stay behind.
    if (Test-Path -LiteralPath (Join-Path $InstallRoot '.removing')) { throw 'The old installation''s staging folder was left behind.' }
}
function Invoke-Uninstall {
    $Uninstaller = Join-Path $InstallRoot 'Uninstall FundsTrace.exe'
    if (-not (Test-Path -LiteralPath $Uninstaller -PathType Leaf)) { throw 'Owned uninstaller is missing.' }
    # _?= keeps the real uninstaller in the waited process; NSIS requires this last and unquoted.
    Invoke-Nsis 'uninstall' $Uninstaller "/S _?=$InstallRoot"
    Wait-Removed
}
function Assert-Sentinel {
    if ([System.IO.File]::ReadAllText((Join-Path $UserRoot 'installer-lifecycle-sentinel.txt')) -cne $SentinelContent) {
        throw 'Synthetic data sentinel changed.'
    }
}
# The background review's per-user traces: its AppContainer profile and its Node's exclusion from
# Windows Error Reporting. The application prepares them on first use; here they are made directly.
$ReviewContainerMappings = 'HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings'
$ReviewCrashExclusions = 'HKCU:\Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications'
$ReviewDumpFolder = Join-Path $env:LOCALAPPDATA 'CrashDumps'
function New-ReviewTraces {
    $Code = 'import sys; sys.path.insert(0, sys.argv[1]); from app.services import review_isolation_win as w; ' +
        'sid = w.container_sid()[1]; assert w.exclude_from_crash_reports(w.NODE_NAME); print(sid)'
    $Sid = (Invoke-Native -FileName $PythonExe -Arguments @('-c', $Code, $ProjectRoot) -Environment $PythonEnvironment -TimeoutSeconds 60).Trim()
    if ($Sid -notmatch '\AS-1-15-2(-\d+){7}\z') { throw 'The review container could not be created for the uninstall check.' }
    # A crash dump of the review's Node as a fail-fast crash would leave it (synthetic bytes).
    [void](New-Item -ItemType Directory -Force -Path $ReviewDumpFolder)
    [IO.File]::WriteAllBytes((Join-Path $ReviewDumpFolder 'fundstrace-review-node.exe.4242.dmp'), [byte[]](1, 2, 3))
    return $Sid
}
function Test-ReviewTraces([string]$Sid) {
    $Excluded = $null -ne (Get-ItemProperty -LiteralPath $ReviewCrashExclusions -Name 'fundstrace-review-node.exe' -ErrorAction SilentlyContinue)
    $Dumps = @(Get-ChildItem -LiteralPath $ReviewDumpFolder -Filter 'fundstrace-review-node.exe.*.dmp' -File -ErrorAction SilentlyContinue).Count
    return [ordered]@{ container = (Test-Path -LiteralPath (Join-Path $ReviewContainerMappings $Sid)); crashExclusion = $Excluded
        crashDumps = $Dumps -gt 0 }
}
function Remove-ReviewTraces([string]$Sid) {
    # Only after the uninstaller failed to: the test's own traces must not outlive it.
    $Code = 'import ctypes, sys; sys.path.insert(0, sys.argv[1]); from app.services import review_isolation_win as w; ' +
        'w.delete_container(); ctypes.WinDLL("wer").WerRemoveExcludedApplication(w.NODE_NAME, 0); w.clear_review_dumps()'
    [void](Invoke-Native -FileName $PythonExe -Arguments @('-c', $Code, $ProjectRoot) -Environment $PythonEnvironment -TimeoutSeconds 60)
    $Traces = Test-ReviewTraces $Sid
    if ($Traces.container -or $Traces.crashExclusion -or $Traces.crashDumps) { throw 'The review traces of this test remain.' }
}
function Assert-InstalledResources {
    foreach ($Relative in @('FundsTrace.exe', 'resources/app.asar', 'resources/backend/funds-trace-backend.exe',
        'resources/backend/build-manifest.json', 'resources/licenses/Analytix-Apache-2.0.txt',
        'resources/licenses/agent-workbench-NOTICES.txt', 'resources/licenses/agent-workbench-bundled-NOTICES.txt',
        'resources/harness-runtime.tar', 'resources/review-runtime.tar', 'resources/runtime-archives.json')) {
        if ((Get-Sha256 (Join-Path $InstallRoot $Relative)) -cne (Get-Sha256 (Join-Path $CandidateRoot $Relative))) {
            throw 'Installed candidate content differs from win-unpacked.'
        }
    }
    $InstalledBackend = Join-Path $InstallRoot 'resources/backend'
    if ((Get-Sha256 (Join-Path $InstalledBackend 'build-manifest.json')) -cne (Get-Sha256 $NativeManifest)) {
        throw 'Installed backend manifest differs from the native build.'
    }
    $Manifest = Get-Content -Raw -LiteralPath $NativeManifest | ConvertFrom-Json
    if ($Manifest.protocol -ne 1 -or $Manifest.platform -cne 'win32' -or $Manifest.arch -cne 'x64') {
        throw 'Unexpected native manifest identity.'
    }
    $InternalRoot = [System.IO.Path]::GetFullPath((Join-Path $InstalledBackend '_internal')) + [System.IO.Path]::DirectorySeparatorChar
    foreach ($Resource in $Manifest.resources.PSObject.Properties) {
        $ResourcePath = [System.IO.Path]::GetFullPath((Join-Path $InternalRoot $Resource.Name))
        if (-not $ResourcePath.StartsWith($InternalRoot, [StringComparison]::OrdinalIgnoreCase) -or
            $Resource.Value -cnotmatch '^[0-9a-f]{64}$' -or (Get-Sha256 $ResourcePath) -cne $Resource.Value) {
            throw 'Installed resource differs from the native manifest.'
        }
    }
    # The local model server: the pinned files, and the Visual C++ runtime by this build's receipt or, where only the
    # candidate is at hand (recheck, published upgrade), byte for byte as in it; Microsoft signature and version floor.
    $LlamaArguments = @((Join-Path $ProjectRoot 'desktop/llama-runtime.cjs'), (Join-Path $InstallRoot 'resources/llama'))
    $LlamaReceipt = Join-Path $ProjectRoot 'build/desktop/llama-receipt.json'
    if (Test-Path -LiteralPath $LlamaReceipt -PathType Leaf) { $LlamaArguments += @('--receipt', $LlamaReceipt) }
    else { $LlamaArguments += @('--same-as', (Join-Path $CandidateRoot 'resources/llama')) }
    [void](Invoke-Native -FileName $NodeExe -Arguments $LlamaArguments -TimeoutSeconds 60)
    [void](Invoke-Native -FileName (Join-Path $InstallRoot "resources/llama/$LlamaServerName") -Arguments @('--version') -TimeoutSeconds 60)
}
function Invoke-Compatibility([string]$Mode, [string]$Fixture) {
    $Result = (Invoke-Native -FileName $NodeExe -Arguments @(
        $UpgradeHelper, $InstallRoot, '--mode', $Mode, '--fixture', $Fixture
    ) -Environment $CompatibilityEnvironment -TimeoutSeconds $(if ($Mode -like 'verify*') { 420 } else { 180 })) | ConvertFrom-Json
    if ($Mode -in @('freeze-prior', 'freeze-relaunch', 'check-prior')) {
        $Required = @('priorLibraryFiles')
    } elseif ($Mode -in @('seed', 'seed-current')) {
        $Required = @('priorBackendSeeded', 'priorExactMoneyAndCurrency', 'priorCanvasAndTracking', 'priorPackageExported', 'priorEofReopened')
    } else {
        $Required = @('upgradedRereadSettled', 'upgradedFactsUnchanged', 'upgradedCanvasAndTracking', 'legacyPackageRoundTrip',
            'upgradedAnalysisPaths', 'upgradedAnalysisCycles', 'upgradedAtomicCanvas', 'upgradedEofReopened', 'upgradedSourceFilesUnchanged')
        if ($Mode -eq 'verify-upgrade') { $Required += 'upgradedDefaultLibraryVerified' }
    }
    foreach ($Name in $Required) {
        if ($Result.$Name -isnot [bool] -or -not $Result.$Name) { throw 'Installed compatibility check failed.' }
    }
    return $Result
}
function Assert-PriorCheckpoint([string]$Sha256) {
    if ($Sha256 -cnotmatch '^[a-f0-9]{64}$' -or
        (Get-Sha256 (Join-Path $PriorDirectory 'fund.duckdb')) -cne $Sha256 -or
        (Test-Path -LiteralPath (Join-Path $PriorDirectory 'fund.duckdb.wal'))) {
        throw 'The prior library changed outside the observed backend lifetime.'
    }
}
function Assert-PresentationPreferences {
    Assert-Sentinel
    if ((Get-Sha256 $PreferenceFile) -cne $PreferenceSha256) { throw 'Presentation preference bytes changed.' }
    # Read the old/new installed archive's actual store, without loading Main or
    # granting a test IPC. Upgrade checks include the old UI's window state.
    $PreferenceReadCode = @'
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { TextDecoder } = require('node:util');
const vm = require('node:vm');
const asar = require('./desktop/node_modules/@electron/asar');
const [archive, directory, expectedJson] = process.argv.slice(1);
function installed(name) {
  assert.ok(['preferences.cjs', 'host-policy.cjs'].includes(name));
  const bytes = asar.extractFile(archive, name), info = asar.statFile(archive, name);
  const sha256 = createHash('sha256').update(bytes).digest('hex');
  let source, utf8 = true;
  try { source = new TextDecoder('utf-8', { fatal: true }).decode(bytes); } catch { utf8 = false; }
  const integrity = !info.integrity || (info.integrity.algorithm === 'SHA256' && info.integrity.hash === sha256);
  const diagnostic = `name=${name}, bytes=${bytes.length}, sha256=${sha256}, utf8=${utf8}, integrity=${integrity}`;
  if (bytes.length !== info.size || !utf8 || !integrity || bytes.includes(0)) {
    throw new Error(`Invalid archived module: ${diagnostic}`);
  }
  const module = { exports: {} };
  const context = { module, exports: module.exports,
    require(request) {
      if (['node:fs', 'node:path', 'node:crypto'].includes(request)) return require(request);
      assert.equal(request, './host-policy.cjs'); return installed('host-policy.cjs');
    } };
  // Compile separately so a parse failure never prints source text into CI logs.
  let compiled;
  try { compiled = new vm.Script(source, { filename: name }); }
  catch { throw new Error(`Archived module syntax rejected: ${diagnostic}`); }
  compiled.runInNewContext(context, { timeout: 5000 });
  return module.exports;
}
const store = installed('preferences.cjs').preferenceStore(directory);
for (const [key, value] of Object.entries(JSON.parse(expectedJson))) assert.equal(store.getItem(key), value);
'@
    [void](Invoke-Native -FileName $NodeExe -Arguments @('-e', $PreferenceReadCode,
        (Join-Path $InstallRoot 'resources/app.asar'), $UserRoot, $PreferenceStoreJson) -TimeoutSeconds 15)
}

try {
    if (-not [System.IO.Path]::IsPathRooted($InstallerPath) -or -not [System.IO.Path]::IsPathRooted($ReportPath)) {
        throw 'Absolute candidate and report paths are required.'
    }
    $InstallerPath = [System.IO.Path]::GetFullPath($InstallerPath)
    $ReportPath = [System.IO.Path]::GetFullPath($ReportPath)
    $Stage = 'reportLocation'
    if (-not (Test-Path -LiteralPath (Split-Path -Parent $ReportPath) -PathType Container)) { throw 'Report directory is missing.' }
    $ReportReady = $true
    if ($PreflightOnly) { $Report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ReportPath -Encoding utf8 }
    $CandidateRoot = Join-Path $ProjectRoot 'build/desktop/electron/win-unpacked'
    $NativeManifest = Join-Path $ProjectRoot 'build/desktop/backend/funds-trace-backend/build-manifest.json'
    $PythonExe = Join-Path $ProjectRoot '.venv/Scripts/python.exe'
    $Stage = 'nodeLookup'
    $NodeExe = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Path
    $LlamaServerName = 'funds-trace-llama-server.exe'
    $WerExclusions = 'HKCU:\Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications'
    if (-not [System.IO.File]::Exists($NodeExe)) { throw 'Node executable is unavailable.' }
    $Stage = 'pythonLookup'
    if (-not [System.IO.File]::Exists($PythonExe)) { throw 'The isolated Python executable is unavailable.' }
    $Stage = 'workingDirectory'
    if (-not [System.IO.Directory]::Exists($ProjectRoot)) { throw 'Source working directory is unavailable.' }
    $Stage = 'candidateIdentity'
    $CurrentVersion = (Get-Content -Raw -LiteralPath (Join-Path $ProjectRoot 'desktop/package.json') | ConvertFrom-Json).version
    if ($CurrentVersion -cnotmatch '^\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?$') { throw 'INVALID_CANDIDATE_VERSION' }
    $Report.targetVersion = $CurrentVersion
    $Stage = 'upgradeBaseline'
    $Baseline = (Invoke-Native -FileName $PythonExe -Arguments @(
        (Join-Path $ProjectRoot 'scripts/upgrade_baseline.py'), '--baseline',
        (Join-Path $ProjectRoot 'desktop/upgrade-baseline.json'), '--package',
        (Join-Path $ProjectRoot 'desktop/package.json')
    ) -TimeoutSeconds 15) | ConvertFrom-Json
    if ($PriorVersion -and $PriorVersion -cne $Baseline.prior.version) { throw 'Requested prior version differs from the current upgrade baseline.' }
    $PriorVersion = $Baseline.prior.version
    $Report.upgradeBaseline = $Baseline
    $Report.checks.upgradeBaseline = 'passed'
    $Stage = 'candidateIdentity'
    $IdentityCode = "const b=require('./desktop/electron-builder.cjs');if(b.appId!=='com.eysn.fundstrace'||b.nsis.guid!==undefined)process.exit(1);"
    [void](Invoke-Native -FileName $NodeExe -Arguments @('-e', $IdentityCode) -TimeoutSeconds 15)
    $Stage = 'defaultAppData'
    $ApplicationData = [Environment]::GetFolderPath([Environment+SpecialFolder]::ApplicationData)
    if (-not $ApplicationData -or -not [System.IO.Path]::IsPathRooted($ApplicationData) -or
        -not $env:APPDATA -or [System.IO.Path]::GetFullPath($env:APPDATA) -ine [System.IO.Path]::GetFullPath($ApplicationData)) {
        throw 'Default user AppData is unavailable.'
    }
    $Stage = 'ciFreshUser'
    $UserRoot = Join-Path $ApplicationData 'FundsTrace'
    if ((Test-Path -LiteralPath $UserRoot) -or @(@(Get-InstallRecords) | Where-Object { $_.HasInstall -or $_.HasUninstall }).Count -gt 0) {
        throw 'The CI user already has FundsTrace state.'
    }
    $Report.checks.ciFreshUser = 'passed'
    if (-not $PreflightOnly) {
    $Stage = 'candidateInputs'
    foreach ($Required in @($InstallerPath, $NativeManifest, $PythonExe, (Join-Path $CandidateRoot 'FundsTrace.exe'))) {
        if (-not (Test-Path -LiteralPath $Required -PathType Leaf)) { throw 'Required candidate input is missing.' }
    }
    $Report.currentInstallerSha256 = Get-Sha256 $InstallerPath
    $Report.currentInstallerBytes = (Get-Item -LiteralPath $InstallerPath).Length
    if ($TestRun -cnotmatch '\A[1-9][0-9]*\z' -or $TestAttempt -cnotmatch '\A[1-9][0-9]*\z' -or
        $TestCommit -cnotmatch '\A[0-9a-f]{40}\z') { throw 'Missing lifecycle run identity.' }
    $Role = if ($FreshInstallOnly) { 'fresh-standard-user' } elseif ($PrivateInAppUpdate) { 'update-user' } elseif ($CiTemporaryRoot) { 'standard-user' } else { 'main' }
    $Report.lifecycle = [ordered]@{
        testRun = $TestRun; testAttempt = $TestAttempt; testCommit = $TestCommit
        accountRole = $Role; targetSha256 = $Report.currentInstallerSha256
    }
    # Invoke-Native removes inherited FUNDS_TRACE_* entries. Only report writers receive this one.
    $ReportEnvironment = @{ FUNDS_TRACE_INSTALL_LIFECYCLE = ($Report.lifecycle | ConvertTo-Json -Compress) }
    $Report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ReportPath -Encoding utf8
    $Stage = 'createTemporary'
    $TemporaryRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("FundsTrace 安装 生命周期 " + [guid]::NewGuid().ToString('N'))
    if ($CiTemporaryRoot) {
        $RequestedRoot = [System.IO.Path]::GetFullPath($CiTemporaryRoot)
        if (-not [System.IO.Path]::IsPathRooted($CiTemporaryRoot) -or
            (Split-Path -Parent $RequestedRoot).TrimEnd('\') -ine ([System.IO.Path]::GetTempPath()).TrimEnd('\') -or
            (Test-Path -LiteralPath $RequestedRoot)) { throw 'CI temporary root must be a new direct child of the test temp directory.' }
        $TemporaryRoot = $RequestedRoot
    }
    [void](New-Item -ItemType Directory -Path $TemporaryRoot)
    $OwnTemporary = $true
    $InstallRoot = Join-Path $TemporaryRoot '应用 安装路径'
    $PriorInstaller = Join-Path $TemporaryRoot 'prior-stable.exe'

    if ($FreshInstallOnly) {
        $Stage = 'freshInstalled'
        $MayHaveInstalled = $true
        Invoke-Nsis 'fresh install' $InstallerPath "/S /D=$InstallRoot"
        Assert-Installed $CurrentVersion
        Assert-InstalledResources
        $Report.currentVersion = $CurrentVersion
        $Report.checks.freshInstalled = 'passed'
        # Establish ownership before the real first GUI, without creating data or preferences.
        if (Test-Path -LiteralPath $UserRoot) { throw 'Unexpected state appeared before first GUI.' }
        [void](New-Item -ItemType Directory -Path $UserRoot)
        $OwnUserData = $true
        [System.IO.File]::WriteAllText((Join-Path $UserRoot 'installer-lifecycle-sentinel.txt'), $SentinelContent)
        foreach ($Relative in @('data-v2', 'preferences.json')) {
            if (Test-Path -LiteralPath (Join-Path $UserRoot $Relative)) { throw 'First GUI must start without database or preferences.' }
        }
        $Stage = 'freshStartup'
        $FreshStartupPath = Join-Path (Split-Path -Parent $ReportPath) 'fresh-startup-smoke.json'
        $FreshStartup = (Invoke-Native -FileName $NodeExe -Arguments @(
            (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs'), $InstallRoot,
            '--report', $FreshStartupPath, '--fresh-startup'
        ) -Environment $ReportEnvironment -TimeoutSeconds 840) | ConvertFrom-Json
        if ($FreshStartup.status -cne 'passed' -or $FreshStartup.mode -cne 'fresh-startup') { throw 'First installed GUI startup failed.' }
        foreach ($Name in @('freshStateInitiallyAbsent', 'installedExecutableStarted', 'authenticatedWorkspaceLoaded',
            'firstWorkspaceEntered', 'defaultCaseSelected', 'defaultCaseEmpty', 'activationFree', 'noPageExceptions', 'normalClose', 'backendReleasedAfterClose', 'clientCreatedDefaultData')) {
            if ($FreshStartup.checks.$Name -isnot [bool] -or -not $FreshStartup.checks.$Name) { throw 'First installed GUI startup check is missing.' }
        }
        Assert-Sentinel
        $FirstPreferenceFile = Join-Path $UserRoot 'preferences.json'
        if (-not (Test-Path -LiteralPath (Join-Path $UserRoot 'data-v2/fund.duckdb') -PathType Leaf) -or
            -not (Test-Path -LiteralPath $FirstPreferenceFile -PathType Leaf)) { throw 'Installed client did not create its own state.' }
        $FirstPreferenceEvidence = (Invoke-Native -FileName $NodeExe -Arguments @(
            '-e', $FreshPreferenceEvidenceCode, 'capture', $FirstPreferenceFile
        ) -TimeoutSeconds 15) | ConvertFrom-Json
        $Report.firstStartupPreferencesBase64 = $FirstPreferenceEvidence.base64
        $Report.firstStartupPreferencesSha256 = $FirstPreferenceEvidence.sha256
        $Report.firstStartupPreferencesBytes = $FirstPreferenceEvidence.bytes
        $Report.checks.freshStartup = 'passed'

        $Stage = 'frozenBackendFormats'
        $FormatFixture = Join-Path $TemporaryRoot 'format-fixtures'
        # The existing development lock supplies fixture-only xlwt; no runtime dependency or seed env.
        # Pin the generator's XML writer even when the parent ran the app with OPENPYXL_LXML=False.
        $FixtureEnvironment = @{ PYTHONUTF8 = '1'; PYTHONDONTWRITEBYTECODE = '1'; PYTHONNOUSERSITE = '1'; OPENPYXL_LXML = 'True' }
        [void](Invoke-Native -FileName $PythonExe -Arguments @(
            (Join-Path $ProjectRoot 'scripts/windows_import_fixtures.py'), '--output-dir', $FormatFixture
        ) -Environment $FixtureEnvironment -TimeoutSeconds 60)
        $FormatReportPath = Join-Path (Split-Path -Parent $ReportPath) 'installed-formats-smoke.json'
        $Formats = (Invoke-Native -FileName $NodeExe -Arguments @(
            (Join-Path $ProjectRoot 'desktop/tests/installed-formats-smoke.cjs'),
            '--backend', (Join-Path $InstallRoot 'resources/backend'), '--fixtures', $FormatFixture,
            '--python', $PythonExe, '--report', $FormatReportPath
        ) -Environment $ReportEnvironment -TimeoutSeconds 420) | ConvertFrom-Json
        if ($Formats.status -cne 'passed') { throw 'Installed frozen backend format checks failed.' }
        $Report.checks.frozenBackendFormats = 'passed'
    } else {
    $Stage = 'priorInstallerDigest'
    Invoke-WebRequest -Uri $Baseline.priorInstallerUrl -OutFile $PriorInstaller -TimeoutSec 180 -MaximumRedirection 5
    $Report.priorInstallerSha256 = Get-Sha256 $PriorInstaller
    $Report.priorInstallerBytes = (Get-Item -LiteralPath $PriorInstaller).Length
    if ($Report.priorInstallerSha256 -cne $Baseline.prior.sha256 -or $Report.priorInstallerBytes -ne $Baseline.prior.bytes) {
        throw 'The prior installer digest or byte count differs from the pinned release.'
    }
    $Report.checks.priorInstallerDigest = 'passed'
    $Stage = 'priorInstalled'
    $MayHaveInstalled = $true
    # /D is NSIS syntax: absolute path, last argument, deliberately no quotes even with spaces.
    Invoke-Nsis 'prior install' $PriorInstaller "/S /D=$InstallRoot"
    Assert-Installed $Baseline.prior.version
    $Report.priorVersion = $Baseline.prior.version; $Report.checks.priorInstalled = 'passed'
    $ObsoleteFile = Join-Path $InstallRoot 'fundstrace-upgrade-obsolete-sentinel.txt'
    if (Test-Path -LiteralPath $ObsoleteFile) { throw 'Unexpected obsolete test file already exists.' }
    [System.IO.File]::WriteAllText($ObsoleteFile, $SentinelContent)

    }

    $Stage = 'syntheticDataSeeded'
    # The earlier absence check establishes ownership; never redirect or reuse a maintainer's data.
    if (-not $FreshInstallOnly) {
        if (Test-Path -LiteralPath $UserRoot) { throw 'Unexpected data appeared before synthetic seeding.' }
        [void](New-Item -ItemType Directory -Path $UserRoot)
        $OwnUserData = $true
        [System.IO.File]::WriteAllText((Join-Path $UserRoot 'installer-lifecycle-sentinel.txt'), $SentinelContent)
    } else { Assert-Sentinel }
    $DataDirectory = Join-Path $UserRoot 'data-v2'
    $PriorDirectory = Join-Path $UserRoot 'data'
    if (-not $FreshInstallOnly) { [void](New-Item -ItemType Directory -Path $PriorDirectory) }
    $PythonEnvironment = @{ FUND_DATA_DIR = $DataDirectory; PYTHONUTF8 = '1'; PYTHONDONTWRITEBYTECODE = '1'; PYTHONNOUSERSITE = '1' }
    $UpgradeFixture = Join-Path $TemporaryRoot 'upgrade-fixture'
    $UpgradeHelper = Join-Path $ProjectRoot 'desktop/tests/upgrade-data-smoke.cjs'
    # .NET and Node can resolve different Windows temp roots. Bind both helpers to
    # the same root that this lifecycle has already checked and used for ownership.
    $CompatibilityTemp = [System.IO.Path]::GetTempPath()
    $CompatibilityEnvironment = @{ TEMP = $CompatibilityTemp; TMP = $CompatibilityTemp }
    $SeedDirectory = if ($FreshInstallOnly) { $DataDirectory } else { $PriorDirectory }
    $CurrentFixture = if ($FreshInstallOnly) { $UpgradeFixture } else { Join-Path $UpgradeFixture 'current' }
    $VerifyMode = if ($FreshInstallOnly) { 'verify' } else { 'verify-upgrade' }
    $PriorData = Invoke-Compatibility $(if ($FreshInstallOnly) { 'seed-current' } else { 'seed' }) $UpgradeFixture
    if ($FreshInstallOnly) {
        $Report.currentSeededDataChecks = [ordered]@{
            currentBackendSeeded = $PriorData.priorBackendSeeded; currentExactMoneyAndCurrency = $PriorData.priorExactMoneyAndCurrency
            currentCanvasAndTracking = $PriorData.priorCanvasAndTracking; currentPackageExported = $PriorData.priorPackageExported
            currentEofReopened = $PriorData.priorEofReopened
        }
    } else { $Report.priorDataChecks = $PriorData }
    if (-not (Test-Path -LiteralPath (Join-Path $SeedDirectory 'fund.duckdb') -PathType Leaf)) { throw 'Synthetic database was not created.' }
    $Report.checks.syntheticDataSeeded = 'passed'
    if ($FreshInstallOnly) { $Report.checks.currentCaseDataWrittenByInstalledBackend = 'passed' }
    else { $Report.checks.priorCaseDataWrittenByInstalledBackend = 'passed' }
    $Stage = 'presentationPreferencesSeeded'
    $PreferenceFile = Join-Path $UserRoot 'preferences.json'
    if (-not $FreshInstallOnly -and (Test-Path -LiteralPath $PreferenceFile)) { throw 'Unexpected preferences appeared before synthetic seeding.' }
    $PriorSnapshot = Get-Content -Raw -LiteralPath (Join-Path $UpgradeFixture 'snapshot.json') | ConvertFrom-Json
    $PreferenceJson = [ordered]@{ fund_case = [string]$PriorSnapshot.original.caseId; fund_edge_type = 'polyline'
        fund_show_ids = '1'; fund_show_photos = '0'; fund_edge_labels = '["money","time","summary","currency"]' } | ConvertTo-Json -Compress
    # Use the actual store's canonical form; the prior UI saves its current case
    # on startup, so a missing newline would create a false byte-retention failure.
    if ($FreshInstallOnly) {
        $FirstPreferenceExpected = @{ base64 = $Report.firstStartupPreferencesBase64
            sha256 = $Report.firstStartupPreferencesSha256; bytes = $Report.firstStartupPreferencesBytes } | ConvertTo-Json -Compress
        [void](Invoke-Native -FileName $NodeExe -Arguments @(
            '-e', $FreshPreferenceEvidenceCode, 'verify', $PreferenceFile, $FirstPreferenceExpected
        ) -TimeoutSeconds 15)
        $BeforeMerge = Get-Sha256 $PreferenceFile
        if ($BeforeMerge -cne $Report.firstStartupPreferencesSha256) { throw 'First GUI preferences changed before fixture merge.' }
        $ClientPreferences = Get-Content -Raw -LiteralPath $PreferenceFile | ConvertFrom-Json -AsHashtable
        if ($ClientPreferences -isnot [Collections.IDictionary]) { throw 'First GUI preferences must be an object.' }
        $UnchangedPreferences = @{}
        $FixturePreferences = $PreferenceJson | ConvertFrom-Json -AsHashtable
        foreach ($Key in $ClientPreferences.Keys) {
            if (-not $FixturePreferences.Contains($Key)) { $UnchangedPreferences[$Key] = $ClientPreferences[$Key] }
        }
        foreach ($Key in $FixturePreferences.Keys) { $ClientPreferences[$Key] = $FixturePreferences[$Key] }
        [System.IO.File]::WriteAllText($PreferenceFile, ($ClientPreferences | ConvertTo-Json -Depth 10 -Compress) + "`n")
        $MergedPreferences = Get-Content -Raw -LiteralPath $PreferenceFile | ConvertFrom-Json -AsHashtable
        foreach ($Key in $UnchangedPreferences.Keys) {
            if (($UnchangedPreferences[$Key] | ConvertTo-Json -Depth 10 -Compress) -cne
                ($MergedPreferences[$Key] | ConvertTo-Json -Depth 10 -Compress)) { throw 'Fixture merge changed a client-owned preference.' }
        }
        $Report.presentationPreferenceFixture = [ordered]@{ beforeSha256 = $BeforeMerge
            afterSha256 = (Get-Sha256 $PreferenceFile); mergedKeys = @($FixturePreferences.Keys | Sort-Object)
            otherClientKeysPreserved = $true }
    } else { [System.IO.File]::WriteAllText($PreferenceFile, $PreferenceJson + "`n") }
    $PreferenceStoreJson = $PreferenceJson
    $PreferenceSha256 = Get-Sha256 $PreferenceFile
    Assert-PresentationPreferences
    $Report.checks.presentationPreferencesSeeded = 'passed'

    if (-not $FreshInstallOnly) {
        if ($PublishedInAppUpdate -and $NextInstaller) { throw 'Published and private update modes cannot be combined.' }
        $Stage = 'priorUiPresentationBaseline'
        Assert-PriorCheckpoint $PriorSnapshot.priorDatabaseSha256
        if ($PriorSnapshot.priorContentsSha256 -cnotmatch '^[a-f0-9]{64}$') { throw 'Missing prior table baseline.' }
        $PriorPresentationConfig = Join-Path $TemporaryRoot 'prior-presentation-baseline.json'
        @{ version=$Baseline.prior.version; preferences=($PreferenceJson | ConvertFrom-Json) } |
            ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $PriorPresentationConfig -Encoding utf8
        $PriorReportRoot = if ($PublishedInAppUpdate -or $PrivateInAppUpdate) { Split-Path -Parent $ReportPath } else { $TemporaryRoot }
        $PriorPresentationReport = Join-Path $PriorReportRoot 'native-prior-presentation-baseline.json'
        $PriorPresentation = (Invoke-Native -FileName $NodeExe -Arguments @(
            (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs'), $InstallRoot,
            '--report', $PriorPresentationReport, '--presentation-baseline', $PriorPresentationConfig
        ) -Environment $ReportEnvironment -TimeoutSeconds 180) | ConvertFrom-Json
        foreach ($Name in @('priorCaseSelected', 'priorPresentationStartupCompleted', 'priorPresentationPreferencesBefore',
            'priorPresentationNativeUserResize', 'priorPresentationWindowPersisted', 'priorPresentationNativeCaptionClose',
            'priorPresentationCleanExit', 'priorPresentationBackendReleased', 'priorPresentationBaselineBytes',
            'priorPresentationNoPageExceptions')) {
            if ($PriorPresentation.checks.$Name -isnot [bool] -or -not $PriorPresentation.checks.$Name) {
                throw 'The prior UI did not establish its presentation baseline.'
            }
        }
        $PriorPresentationBaseline = $PriorPresentation.presentationBaseline
        Assert-PriorCheckpoint $PriorPresentation.priorCheckpointSha256
        if ($PriorPresentation.status -cne 'passed' -or
            $PriorPresentationBaseline.priorVersion -cne $Baseline.prior.version -or
            $PriorPresentationBaseline.originalSha256 -cne $PreferenceSha256 -or
            $PriorPresentationBaseline.baselineSha256 -cnotmatch '^[a-f0-9]{64}$' -or
            $PriorPresentationBaseline.expectedDefaultCaseSha256 -cnotmatch '^[a-f0-9]{64}$' -or
            $PriorPresentationBaseline.expectedDefaultCaseSha256 -ceq $PriorPresentationBaseline.baselineSha256 -or
            $PriorPresentationBaseline.windowStateRendererReadable -isnot [bool] -or
            $PriorPresentationBaseline.windowStateRendererReadable) {
            throw 'The prior UI presentation baseline has an invalid identity.'
        }
        foreach ($Name in @('originalPreferencesUnchanged', 'onlyExpectedKeys', 'windowStateMatchesNative',
            'nativeUserResizeObserved', 'nativeCaptionCloseObserved', 'processExitedZero', 'backendReleased',
            'closePreservedPreferenceBytes')) {
            if ($PriorPresentationBaseline.$Name -isnot [bool] -or -not $PriorPresentationBaseline.$Name) {
                throw 'The prior UI presentation baseline was not fully verified.'
            }
        }
        if ((Get-Sha256 $PreferenceFile) -cne $PriorPresentationBaseline.baselineSha256) {
            throw 'Prior presentation bytes changed after the old client closed.'
        }
        # Only the real old client's native resize/close established this full
        # file. Freeze its SHA before upgrading, then retain exact byte checks.
        # Renderer expectations stay at the original five keys: window state is
        # Main-owned and must remain unreadable through the preference IPC.
        $PreferenceSha256 = $PriorPresentationBaseline.baselineSha256
        $PreferenceStoreJson = [System.IO.File]::ReadAllText($PreferenceFile)
        Assert-PresentationPreferences
        $Report.priorUiPresentationBaseline = $PriorPresentationBaseline
        $Report.checks.priorUiPresentationBaseline = 'passed'
        $Stage = 'upgradedSameIdentity'
    if ($PublishedInAppUpdate -or $PrivateInAppUpdate) {
        $UpdateConfig = Join-Path $TemporaryRoot 'production-update.json'
        $UpdateSettings = Get-Content -Raw -LiteralPath (Join-Path $InstallRoot 'resources/app-update.yml')
        if ($UpdateSettings -cnotmatch '(?m)^provider: generic\s*$' -or
            $UpdateSettings -cnotmatch '(?m)^url: https://analytix\.top/fundstrace/\s*$') {
            throw 'The installed prior release does not use the fixed official update source.'
        }
        $Report.checks.productionUpdateOfficialFeedConfigured = 'passed'
        $CacheMatch = [regex]::Match($UpdateSettings, '(?m)^updaterCacheDirName: ([a-z0-9-]+)\s*$')
        if (-not $CacheMatch.Success) { throw 'Installed updater cache identity is missing.' }
        $Sha512 = [Convert]::ToBase64String([Security.Cryptography.SHA512]::HashData([IO.File]::ReadAllBytes($InstallerPath)))
        $UpdateJourney = @{ currentVersion=$Baseline.prior.version; version=$CurrentVersion; installerSha256=$Report.currentInstallerSha256
            installerSha512=$Sha512; installerBytes=$Report.currentInstallerBytes; preferences=($PreferenceJson | ConvertFrom-Json)
            cacheDirectoryName=$CacheMatch.Groups[1].Value }
        if ($PrivateInAppUpdate) {
            $SharedCertificate = Get-Content -Raw -LiteralPath $TrustedCertificateFixture | ConvertFrom-Json
            $UpdateJourney.privateFeed = Join-Path $TemporaryRoot 'private-feed.json'
            @{ version=$CurrentVersion; installer=$InstallerPath; pfx=$SharedCertificate.pfx; passphrase=$SharedCertificate.passphrase } |
                ConvertTo-Json | Set-Content -LiteralPath $UpdateJourney.privateFeed -Encoding utf8
        }
        $UpdateJourney | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $UpdateConfig -Encoding utf8
        $UpdateReportPath = Join-Path (Split-Path -Parent $ReportPath) 'native-production-update.json'
        $UpdateScreenshot = Join-Path (Split-Path -Parent $ReportPath) 'native-production-update.png'
        Assert-PriorCheckpoint $PriorPresentation.priorCheckpointSha256
        $UpdateJson = Invoke-Native -FileName $NodeExe -Arguments @(
            (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs'), $InstallRoot,
            '--report', $UpdateReportPath, '--screenshot', $UpdateScreenshot, '--production-update', $UpdateConfig
        ) -Environment $ReportEnvironment -TimeoutSeconds 720
        $UpdateReport = $UpdateJson | ConvertFrom-Json
        if ($UpdateReport.status -cne 'passed' -or $UpdateReport.checks.priorCaseSelected -isnot [bool] -or
            -not $UpdateReport.checks.priorCaseSelected -or $UpdateReport.updateCycle.currentVersion -cne $Baseline.prior.version -or
            $UpdateReport.updateCycle.nextVersion -cne $CurrentVersion) { throw 'Published update journey did not pass.' }
        foreach ($Name in @('installedProductionUpdateConfirmedRestart','productionUpdateOldBackendReleased','productionUpdateNoPageExceptions')) {
            if ($UpdateReport.checks.$Name -isnot [bool] -or -not $UpdateReport.checks.$Name) { throw 'Prior update exit proof missing.' }
        }
        # The new GUI can already be running. Neither its own data-v2 nor its
        # legitimate case selection belongs to the old backend checkpoint.
        Assert-PriorCheckpoint $UpdateReport.priorCheckpointSha256
        [void](Invoke-Compatibility 'freeze-relaunch' $UpgradeFixture)
        Assert-PriorCheckpoint $UpdateReport.priorCheckpointSha256
        $Stage = 'productionUpdateAutoRelaunch'
        $QueryPath = (Join-Path $InstallRoot 'FundsTrace.exe').Replace('\','\\').Replace("'","\'")
        $Relaunched = $null
        # The relaunch follows a full silent replacement (~4 minutes on GitHub machines until the runtime ships archived).
        $Deadline = [DateTime]::UtcNow.AddSeconds(600)
        do {
            foreach ($Owned in @(Get-CimInstance Win32_Process -Filter "ExecutablePath='$QueryPath'")) {
                $Process = Get-Process -Id $Owned.ProcessId -ErrorAction SilentlyContinue
                if ($null -ne $Process -and $Process.MainWindowHandle -ne [IntPtr]::Zero -and
                    $Process.MainWindowTitle -ceq '循迹 FundsTrace' -and
                    $Process.SessionId -eq [Diagnostics.Process]::GetCurrentProcess().SessionId -and
                    $Process.Path -ieq (Join-Path $InstallRoot 'FundsTrace.exe') -and
                    ([Diagnostics.FileVersionInfo]::GetVersionInfo($Process.Path).ProductVersion.Split('.')[0..2] -join '.') -ceq $CurrentVersion) {
                    Assert-Installed $CurrentVersion
                    $Relaunched = $Process; break
                }
            }
            if ($null -eq $Relaunched) { Start-Sleep -Milliseconds 200 }
        } while ($null -eq $Relaunched -and [DateTime]::UtcNow -lt $Deadline)
        if ($null -eq $Relaunched) { throw 'Published update did not automatically reopen the new version.' }
        . (Join-Path $ProjectRoot 'desktop/tests/installed-update-relaunch.ps1')
        $ReadyWindow = $Relaunched.MainWindowHandle
        $UpdatedBackend = Wait-UpdatedWorkspace $Relaunched $InstallRoot $UserRoot '1' '默认案件'
        $Report.checks.productionUpdateAutoRelaunch = 'passed'
        $Stage = 'productionUpdateRelaunchClose'
        Add-Type @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class FundsTraceUpdateWindowState {
  [StructLayout(LayoutKind.Sequential)] struct Rect { public int Left, Top, Right, Bottom; }
  delegate bool EnumWindowProc(IntPtr window, IntPtr state);
  [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr window);
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr window);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);
  [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowProc callback, IntPtr state);
  [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window, out Rect rectangle);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder name, int maximum);
  [DllImport("user32.dll")] public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
  public static bool OwnedWindow(IntPtr window, uint processId) {
    uint actual;
    return IsWindow(window) && GetWindowThreadProcessId(window, out actual) != 0 && actual == processId;
  }
  public static int VisibleWindowCount(uint processId) {
    int count = 0;
    EnumWindowProc callback = (window, state) => {
      if (OwnedWindow(window, processId) && IsWindowVisible(window)) count++;
      return true;
    };
    if (!EnumWindows(callback, IntPtr.Zero)) throw new InvalidOperationException("WINDOW_ENUMERATION_FAILED");
    return count;
  }
  public static string Kind(IntPtr window) {
    var name = new StringBuilder(256);
    if (GetClassName(window, name, name.Capacity) == 0) return "unavailable";
    var value = name.ToString();
    return value == "Chrome_WidgetWin_1" || value == "Chrome_WidgetWin_0" || value == "#32770" ? value : "other";
  }
  public static int[] CaptureBounds(IntPtr window, uint processId) {
    Rect rectangle;
    if (!OwnedWindow(window, processId) || !IsWindowVisible(window) || !GetWindowRect(window, out rectangle))
      throw new InvalidOperationException("BOUND_WINDOW_UNAVAILABLE");
    int width = rectangle.Right - rectangle.Left, height = rectangle.Bottom - rectangle.Top;
    if (width <= 0 || height <= 0 || width > 8192 || height > 8192 || (long)width * height > 16777216)
      throw new InvalidOperationException("BOUND_WINDOW_GEOMETRY_INVALID");
    return new[] { rectangle.Left, rectangle.Top, width, height };
  }
}
'@
        $Relaunched.Refresh()
        # Keep the original HWND for read-only failure observations. Handles,
        # IDs, titles and paths never enter the report.
        $CloseWindow = $Relaunched.MainWindowHandle
        $SameWindowsSession = $null
        try { $SameWindowsSession = [Diagnostics.Process]::GetCurrentProcess().SessionId -eq $Relaunched.SessionId }
        catch { <# Session metadata is diagnostic only. #> }
        $Report.productionUpdateClose = [ordered]@{ windowPresent=($Relaunched.MainWindowHandle -ne [IntPtr]::Zero)
            workspaceTitle=($Relaunched.MainWindowTitle -ceq '循迹 FundsTrace')
            windowEnabled=[FundsTraceUpdateWindowState]::IsWindowEnabled($Relaunched.MainWindowHandle)
            windowVisible=[FundsTraceUpdateWindowState]::IsWindowVisible($Relaunched.MainWindowHandle)
            sameWindowsSession=$SameWindowsSession
            responding=$Relaunched.Responding; requestSent=$false; exited=$false }
        if (-not ($Report.productionUpdateClose.windowPresent -and $Report.productionUpdateClose.workspaceTitle -and
            $Report.productionUpdateClose.windowEnabled -and $Report.productionUpdateClose.windowVisible -and
            $SameWindowsSession -and $Report.productionUpdateClose.responding) -or $UpdatedBackend.HasExited -or
            $CloseWindow -ne $ReadyWindow) {
            throw 'Updated workspace changed before close.'
        }
        $Report.productionUpdateClose.requestSent = $Relaunched.CloseMainWindow()
        if (-not $Report.productionUpdateClose.requestSent) { throw 'Updated application did not accept a normal close request.' }
        $Report.productionUpdateClose.exited = $Relaunched.WaitForExit(30000)
        if (-not $Report.productionUpdateClose.exited) {
            $AfterClose = [ordered]@{ windowQuerySucceeded=$false; processAlive=$null
                originalWindowExists=$null; originalWindowProcessBound=$null; visibleTopLevelWindowCount=$null
                originalWindowVisible=$null; originalWindowEnabled=$null; currentWindowIsOriginal=$null; currentWindowKind=$null
                mainWindowPresent=$null; workspaceTitle=$null; windowEnabled=$null; windowVisible=$null; responding=$null
                backendQuerySucceeded=$false; directOwnedBackendCount=$null }
            $Report.productionUpdateClose.afterTimeout = $AfterClose
            try {
                $Relaunched.Refresh()
                $AfterClose.processAlive = -not $Relaunched.HasExited
                $AfterClose.originalWindowExists = [FundsTraceUpdateWindowState]::IsWindow($CloseWindow)
                $AfterClose.originalWindowProcessBound = [FundsTraceUpdateWindowState]::OwnedWindow($CloseWindow, [uint32]$Relaunched.Id)
                $AfterClose.originalWindowVisible = [FundsTraceUpdateWindowState]::IsWindowVisible($CloseWindow)
                $AfterClose.originalWindowEnabled = [FundsTraceUpdateWindowState]::IsWindowEnabled($CloseWindow)
                $AfterClose.visibleTopLevelWindowCount = [FundsTraceUpdateWindowState]::VisibleWindowCount([uint32]$Relaunched.Id)
                if ($AfterClose.processAlive) {
                    $CurrentWindow = $Relaunched.MainWindowHandle
                    $AfterClose.currentWindowIsOriginal = $CurrentWindow -eq $CloseWindow
                    $AfterClose.currentWindowKind = [FundsTraceUpdateWindowState]::Kind($CurrentWindow)
                    $AfterClose.mainWindowPresent = $CurrentWindow -ne [IntPtr]::Zero
                    if ($AfterClose.mainWindowPresent) {
                        $AfterClose.workspaceTitle = $Relaunched.MainWindowTitle -ceq '循迹 FundsTrace'
                        $AfterClose.windowEnabled = [FundsTraceUpdateWindowState]::IsWindowEnabled($CurrentWindow)
                        $AfterClose.windowVisible = [FundsTraceUpdateWindowState]::IsWindowVisible($CurrentWindow)
                        $AfterClose.responding = $Relaunched.Responding
                    }
                }
                $AfterClose.windowQuerySucceeded = $true
            } catch { <# Missing observations remain null; never substitute a successful close. #> }
            try {
                $BackendQueryPath = (Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe').Replace('\','\\').Replace("'","\'")
                $AfterClose.directOwnedBackendCount = @(Get-CimInstance Win32_Process -Filter (
                    "ParentProcessId=$($Relaunched.Id) AND ExecutablePath='$BackendQueryPath'") -ErrorAction Stop).Count
                $AfterClose.backendQuerySucceeded = $true
            } catch { <# An unavailable query is not evidence that the owned backend exited. #> }
            $Capture = [ordered]@{ attempted=$true; captured=$false; processBound=$null; failureCode='CAPTURE_NOT_COMPLETED'
                source='bound-owned-visible-window-composite'; scope='synthetic-CI-profile-only; not-DPI-acceptance' }
            $Report.productionUpdateClose.capture = $Capture
            $CaptureBitmap = $null; $CaptureGraphics = $null; $CaptureDpi = [IntPtr]::Zero
            try {
                # Caption acceptance requires normal window geometry. This
                # bound capture also observes an owned post-close modal.
                $CapturePath = Join-Path (Split-Path -Parent $ReportPath) 'native-production-update.update-relaunch-close-timeout.png'
                if (Test-Path -LiteralPath $CapturePath) { throw 'Diagnostic capture must be new.' }
                $Relaunched.Refresh()
                $CaptureDpi = [FundsTraceUpdateWindowState]::SetThreadDpiAwarenessContext([IntPtr](-4))
                $CaptureBounds = [FundsTraceUpdateWindowState]::CaptureBounds($Relaunched.MainWindowHandle, [uint32]$Relaunched.Id)
                $Capture.processBound = $true
                Add-Type -AssemblyName System.Drawing
                $CaptureBitmap = [Drawing.Bitmap]::new($CaptureBounds[2], $CaptureBounds[3])
                $CaptureGraphics = [Drawing.Graphics]::FromImage($CaptureBitmap)
                $CaptureGraphics.CopyFromScreen($CaptureBounds[0], $CaptureBounds[1], 0, 0, $CaptureBitmap.Size)
                $CaptureBitmap.Save($CapturePath, [Drawing.Imaging.ImageFormat]::Png)
                $Capture.captured = $true; $Capture.failureCode = $null
            } catch { $Capture.failureCode = 'BOUND_WINDOW_CAPTURE_FAILED' }
            finally {
                if ($CaptureGraphics) { $CaptureGraphics.Dispose() }
                if ($CaptureBitmap) { $CaptureBitmap.Dispose() }
                if ($CaptureDpi -ne [IntPtr]::Zero) { [void][FundsTraceUpdateWindowState]::SetThreadDpiAwarenessContext($CaptureDpi) }
            }
            throw 'Updated application did not finish its normal close.'
        }
        Assert-UpdatedExit $Relaunched $UpdatedBackend $InstallRoot
        $Report.productionUpdateClose.processExitedZero = $true
        $Report.productionUpdateClose.backendReleased = $true
        $Report.checks.productionUpdateRelaunchClose = 'passed'
    } else {
        [void](Invoke-Compatibility 'freeze-prior' $UpgradeFixture)
        Assert-PriorCheckpoint $PriorPresentation.priorCheckpointSha256
        # Let NSIS find the existing custom directory from its registered identity.
        Invoke-Nsis 'upgrade' $InstallerPath '/S'
    }
    Assert-NoStaging
    Assert-Installed $CurrentVersion
    Assert-Sentinel
    $Report.currentVersion = $CurrentVersion; $Report.checks.upgradedSameIdentity = 'passed'
    $Stage = 'obsoleteInstalledFileRemoved'
    if (Test-Path -LiteralPath $ObsoleteFile) { throw 'The old installation retained the obsolete test file.' }
    $Report.checks.obsoleteInstalledFileRemoved = 'passed'

    }

    $Stage = 'installedResourceIntegrity'
    $ExpectedIcon = Join-Path $ProjectRoot 'desktop/assets/icon.ico'
    $IconHelper = Join-Path $ProjectRoot 'desktop/tests/windows-icon-resources.cjs'
    $Report.iconResources = [ordered]@{}
    foreach ($Name in @('FundsTrace.exe', 'Uninstall FundsTrace.exe')) {
        $IconJson = Invoke-Native -FileName $NodeExe -Arguments @($IconHelper, (Join-Path $InstallRoot $Name), $ExpectedIcon) -TimeoutSeconds 30
        $Icon = $IconJson | ConvertFrom-Json
        if ($Icon.status -cne 'passed') { throw 'Installed executable icon mismatch.' }
        $Report.iconResources[$Name] = $Icon
    }
    $Report.checks.installedExecutableIcons = 'passed'
    $Stage = 'installedShortcutIcons'
    $ShortcutJson = Invoke-Native -FileName (Join-Path $PSHOME 'pwsh.exe') -Arguments @(
        '-NoLogo', '-NoProfile', '-NonInteractive', '-File', (Join-Path $PSScriptRoot 'test-windows-brand-icon.ps1'),
        '-InstallRoot', $InstallRoot, '-ExpectedIco', $ExpectedIcon
    ) -TimeoutSeconds 30 -CaptureIconFailure
    $Report.shortcutIcons = $ShortcutJson | ConvertFrom-Json
    if ($Report.shortcutIcons.status -cne 'passed') { throw 'Installed shortcut icon mismatch.' }
    $Report.checks.installedShortcutIcons = 'passed'
    $Stage = 'installedResourceIntegrity'
    Assert-InstalledResources
    $InstalledBackend = Join-Path $InstallRoot 'resources/backend'
    $Report.checks.installedResourceIntegrity = 'passed'
    if (-not $FreshInstallOnly) {
        $Stage = 'upgradeFirstStartup'
        if (-not ($PublishedInAppUpdate -or $PrivateInAppUpdate)) {
            # NSIS must leave the prior bytes intact. Only the real new GUI may
            # create the current library and select its sole default case.
            Assert-PresentationPreferences
            $First = (Invoke-Native -FileName $NodeExe -Arguments @(
                (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs'), $InstallRoot,
                '--report', (Join-Path $TemporaryRoot 'upgrade-startup.json'), '--upgrade-startup'
            ) -Environment $ReportEnvironment -TimeoutSeconds 840) | ConvertFrom-Json
            if ($First.status -cne 'passed' -or $First.mode -cne 'upgrade-startup') { throw 'First upgraded GUI startup failed.' }
            foreach ($Name in @('onlyPriorLibraryPresent', 'installedExecutableStarted', 'authenticatedWorkspaceLoaded',
                'firstWorkspaceEntered', 'defaultCaseEmpty', 'defaultCaseSelected', 'activationFree', 'noPageExceptions', 'normalClose',
                'backendReleasedAfterClose', 'clientCreatedDefaultData')) {
                if ($First.checks.$Name -isnot [bool] -or -not $First.checks.$Name) { throw 'Upgraded startup check is missing.' }
            }
        }
        [void](Invoke-Compatibility 'check-prior' $UpgradeFixture)
        # Both startup paths persist exactly one legitimate change. Compute
        # expectations from the frozen prior UI, never from the new file.
        $PreferenceSha256 = $PriorPresentationBaseline.expectedDefaultCaseSha256
        $ExpectedPreferences = $PreferenceStoreJson | ConvertFrom-Json -AsHashtable
        $ExpectedPreferences['fund_case'] = '1'
        $PreferenceStoreJson = $ExpectedPreferences | ConvertTo-Json -Compress
        Assert-PresentationPreferences
        # This refuses a missing or nonempty default library before any write.
        [void](Invoke-Compatibility 'seed-current' $CurrentFixture)
        $Report.checks.upgradeFirstStartup = 'passed'
    }
    $Stage = $(if ($FreshInstallOnly) { 'currentPresentationPreferences' } else { 'upgradedPresentationPreferences' })
    Assert-PresentationPreferences
    $Report.checks[$Stage] = 'passed'

    $Stage = $(if ($FreshInstallOnly) { 'currentSeededCaseData' } else { 'upgradedExistingCaseData' })
    $UpgradedData = Invoke-Compatibility $VerifyMode $UpgradeFixture
    if ($FreshInstallOnly) {
        $Report.currentDataChecks = [ordered]@{}
        foreach ($Property in $UpgradedData.PSObject.Properties) {
            $Name = $Property.Name -creplace '^upgraded', 'current' -creplace '^legacyPackage', 'currentPackage'
            $Report.currentDataChecks[$Name] = $Property.Value
        }
        $Report.checks.currentSeededCaseData = 'passed'; $Report.checks.currentPackageCompatible = 'passed'
        $Report.checks.currentAnalysisAndAtomicCanvas = 'passed'
    } else {
        $Report.upgradedDataChecks = $UpgradedData
        $Report.checks.upgradedExistingCaseData = 'passed'
        $Report.checks.legacyCasePackageCompatible = 'passed'
        $Report.checks.upgradedAnalysisAndAtomicCanvas = 'passed'
    }

    $Stage = 'busyReplacementRefused'
    # The in-app update runs this same silent replacement. A file held open inside the installation (by a
    # process outside it, so the process gate passes) makes the old uninstaller refuse: the silent installer
    # must then end with an error, promptly and without a dialog, and leave the installation unchanged.
    $Held = [IO.File]::Open((Join-Path $InstallRoot 'resources/app.asar'), 'Open', 'Read', 'Read')
    try {
        $Busy = [Diagnostics.Process]::Start([Diagnostics.ProcessStartInfo]@{ FileName = $InstallerPath; Arguments = '/S'; UseShellExecute = $false })
        $Watch = [Diagnostics.Stopwatch]::StartNew()
        $Ended = $Busy.WaitForExit(240000)
        Write-Host ("NSIS busy replacement: {0:N1} s" -f $Watch.Elapsed.TotalSeconds)
        if (-not $Ended) { $script:TimedOutProcesses.Add($Busy); [void]$Busy.CloseMainWindow(); throw 'A refused silent replacement did not end.' }
        if ($Busy.ExitCode -eq 0) { throw 'A silent replacement over a busy installation reported success.' }
    } finally { $Held.Dispose() }
    Assert-NoStaging
    Assert-Installed $CurrentVersion
    Assert-InstalledResources
    Assert-Sentinel

    $Stage = 'reviewTracesMade'
    $ReviewSid = New-ReviewTraces
    $Traces = Test-ReviewTraces $ReviewSid
    if (-not ($Traces.container -and $Traces.crashExclusion -and $Traces.crashDumps)) { throw 'The review traces were not made.' }
    $Stage = 'sameVersionReinstalled'
    $ReinstallDatabaseSha256 = Get-Sha256 (Join-Path $DataDirectory 'fund.duckdb')
    # Started from inside the installation, as the in-app update starts it (it inherits the app's working directory).
    Invoke-Nsis 'reinstall' $InstallerPath '/S' $InstallRoot
    Assert-Installed $CurrentVersion
    Assert-Sentinel
    $Report.checks.sameVersionReinstalled = 'passed'
    $Stage = 'reviewTracesKeptOnUpdate'
    # Replacing an installation runs the old uninstaller with --updated: the traces stay.
    $Traces = Test-ReviewTraces $ReviewSid
    if (-not ($Traces.container -and $Traces.crashExclusion)) { throw 'Replacing the installation removed the review traces.' }
    $Report.checks.reviewTracesKeptOnUpdate = 'passed'
    $Stage = 'reinstalledResourceIntegrity'
    Assert-InstalledResources
    $Report.checks.reinstalledResourceIntegrity = 'passed'
    $Stage = 'reinstalledDataFilesUnchanged'
    if ((Get-Sha256 (Join-Path $DataDirectory 'fund.duckdb')) -cne $ReinstallDatabaseSha256) { throw 'Same-version reinstall changed the closed database.' }
    $Report.checks.reinstalledDataFilesUnchanged = 'passed'
    $Stage = 'reinstalledPresentationPreferences'
    Assert-PresentationPreferences
    $Report.checks.reinstalledPresentationPreferences = 'passed'
    $Stage = 'reinstalledExistingCaseData'
    if (-not $FreshInstallOnly) { [void](Invoke-Compatibility 'check-prior' $UpgradeFixture) }
    $ReinstalledData = Invoke-Compatibility $VerifyMode $UpgradeFixture
    if ($FreshInstallOnly) {
        $Report.reinstalledDataChecks = [ordered]@{}
        foreach ($Property in $ReinstalledData.PSObject.Properties) {
            $Name = $Property.Name -creplace '^upgraded', 'current' -creplace '^legacyPackage', 'currentPackage'
            $Report.reinstalledDataChecks[$Name] = $Property.Value
        }
    } else { $Report.reinstalledDataChecks = $ReinstalledData }
    $Report.checks.reinstalledExistingCaseData = 'passed'

    $Stage = 'installedBackendWithoutActivation'
    $HelperJson = Invoke-Native -FileName $NodeExe -Arguments @((Join-Path $ProjectRoot 'desktop/tests/installed-data-smoke.cjs'), $InstallRoot) -TimeoutSeconds 210
    $Helper = $HelperJson | ConvertFrom-Json
    $ExpectedHelperChecks = @('defaultUserData', 'seededCaseRead', 'activationFree', 'desktopAuthentication', 'caseCreatedAndReopened', 'eofShutdown', 'noLicenseFileGenerated')
    if (@($Helper.PSObject.Properties).Count -ne $ExpectedHelperChecks.Count) { throw 'Unexpected installed backend report.' }
    foreach ($Name in $ExpectedHelperChecks) {
        if ($Helper.$Name -isnot [bool] -or -not $Helper.$Name) { throw 'Installed backend did not satisfy its check.' }
    }
    $Report.checks.installedBackendWithoutActivation = 'passed'
    $Report.checks.installedBackendAuthentication = 'passed'
    $Report.checks.syntheticCaseCreatedAndReopened = 'passed'
    $Report.checks.eofShutdown = 'passed'

    $Stage = 'installedImportRecovery'
    $ImportReportPath = Join-Path (Split-Path -Parent $ReportPath) 'native-import-recovery-smoke.json'
    $ImportJson = Invoke-Native -FileName $NodeExe -Arguments @(
        (Join-Path $ProjectRoot 'desktop/tests/import-recovery-smoke.cjs'), $InstalledBackend, '--report', $ImportReportPath
    ) -Environment $ReportEnvironment -TimeoutSeconds 240
    $ImportHelper = $ImportJson | ConvertFrom-Json
    if ($ImportHelper.status -cne 'passed') { throw 'Installed backend import recovery failed.' }
    $Report.checks.installedImportRecovery = 'passed'
    $Report.limits.importRecovery = 'installed-backend-public-api-process-restart; not Windows interactive task recovery'

    $Stage = 'installedApplicationStartupClose'
    $StartupClosePath = Join-Path $TemporaryRoot 'installed-startup-close.json'
    try {
        $StartupCloseJson = Invoke-Native -FileName $NodeExe -Arguments @(
            (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs'), $InstallRoot,
            '--report', $StartupClosePath, '--startup-close'
        ) -Environment $ReportEnvironment -TimeoutSeconds 180
    } finally {
        # Keep the helper's own report (check names only) beside this report, so a failure shows which check it was.
        # A failed copy must neither hide the step's own error nor fail a step that passed.
        try {
            if (Test-Path -LiteralPath $StartupClosePath) {
                Copy-Item -LiteralPath $StartupClosePath (Join-Path (Split-Path -Parent $ReportPath) 'startup-close.json') -Force
            }
        } catch { }
    }
    $StartupCloseHelper = $StartupCloseJson | ConvertFrom-Json
    if ($StartupCloseHelper.status -cne 'passed') { throw 'Installed startup close did not complete.' }
    $Report.startupCloseChecks = [ordered]@{}
    foreach ($Name in @('installedStartupCloseBusinessPaused', 'installedStartupCloseNativeCaption',
        'installedStartupCloseCleanExit', 'installedStartupCloseBackendReleased', 'installedStartupCloseNoPageExceptions')) {
        if ($StartupCloseHelper.checks.$Name -isnot [bool] -or -not $StartupCloseHelper.checks.$Name) {
            throw 'Installed startup close did not satisfy its check.'
        }
        $Report.startupCloseChecks[$Name] = $true
    }
    $Report.checks.installedApplicationStartupClose = 'passed'

    # The Agent panel's Harness ships as an archive: the first start unpacks it in the background to
    # %LOCALAPPDATA%\FundsTrace\r\h-<id> and marks it h-<id>.ok after a full check (desktop/runtime-unpack.cjs).
    # Use the normal installed entry point. A command-line override would hide a disabled panel.
    $Stage = 'harnessRuntimeUnpacked'
    $Archives = Get-Content -Raw -LiteralPath (Join-Path $InstallRoot 'resources/runtime-archives.json') | ConvertFrom-Json
    if ($Archives.harness.id -cnotmatch '^[0-9a-f]{8}$') { throw 'Unexpected runtime archive receipt.' }
    $UnpackRoot = Join-Path $env:LOCALAPPDATA 'FundsTrace\r'
    $UnpackMarker = Join-Path $UnpackRoot "h-$($Archives.harness.id).ok"
    # A reused machine may hold a tree from an earlier run: start from none, so the first start really unpacks.
    if (Test-Path -LiteralPath $UnpackRoot) {
        & "$env:SystemRoot\System32\cmd.exe" /d /c rd /s /q "\\?\$UnpackRoot"
        if (Test-Path -LiteralPath $UnpackRoot) { throw 'An earlier unpacked runtime could not be removed.' }
    }
    # Start-up evidence: Main prints '[agent-workbench] <role> Host started {phase timings in ms, sinceLaunch}' when a
    # Host is ready. Only those fixed lines are kept, and of them only named whole numbers; reading them never fails
    # a step (a line not seen just leaves the evidence empty).
    $AgentHostStarts = [Collections.Generic.List[object]]::new()
    # The pipe is drained to its end whatever a line holds (a full pipe would stall the app): only reading itself
    # stopping (end of output, a fault) ends it, and a line that does not parse is skipped.
    function Read-AgentHostStarts($Reader, $State, [string]$Start, $Watch) {
        while ($null -ne $State.Pending -and $State.Pending.IsCompleted) {
            if ($State.Pending.IsFaulted -or $State.Pending.IsCanceled) { $State.Pending = $null; return }
            $Line = $State.Pending.Result
            if ($null -eq $Line) { $State.Pending = $null; return }
            try { $State.Pending = $Reader.ReadLineAsync() } catch { $State.Pending = $null }
            if ($Line -cnotmatch '\A\[agent-workbench\] (case|settings|tools) Host started (\{[^{}]{1,600}\})\r?\z') { continue }
            $Role = $Matches[1]; $Json = $Matches[2]
            try {
                $Timings = [ordered]@{}
                foreach ($Property in ($Json | ConvertFrom-Json).PSObject.Properties) {
                    $Value = $Property.Value
                    if ($Property.Name -cmatch '\A[A-Za-z]{1,40}\z' -and ($Value -is [int] -or $Value -is [long]) -and $Value -ge 0 -and $Value -le 3600000) {
                        $Timings[$Property.Name] = [long]$Value
                    }
                }
                if ($AgentHostStarts.Count -lt 16) {
                    $AgentHostStarts.Add([ordered]@{ start = $Start; role = $Role; seenAfterSeconds = [math]::Round($Watch.Elapsed.TotalSeconds, 1); timings = $Timings })
                }
            } catch { }
        }
    }
    # Check this exact installation, never other Node processes. A query
    # failure, or a run that never saw a Host, is not evidence of cleanup.
    $AgentNodePath = (Join-Path $InstallRoot 'resources/harness-node/bin/node.exe').Replace('\','\\').Replace("'","\'")
    # agent-guard.exe starts each Host and stays as its parent (desktop/agent-guard).
    $AgentGuardPath = (Join-Path $InstallRoot 'resources/agent-guard.exe').Replace('/','\').Replace('\','\\').Replace("'","\'")
    function Get-InstalledAgentProcesses {
        Get-CimInstance Win32_Process -Filter "ExecutablePath='$AgentNodePath' OR ExecutablePath='$AgentGuardPath'" -Property ProcessId,ParentProcessId,Name -ErrorAction Stop
    }
    # The Hosts of this app: Node processes it started itself or through a guard of its own.
    function Get-LiveAgentHosts([int]$AppId) {
        $Processes = @(Get-InstalledAgentProcesses)
        $Starters = @($AppId) + @($Processes | Where-Object { $_.Name -eq 'agent-guard.exe' -and $_.ParentProcessId -eq $AppId } | ForEach-Object { [int]$_.ProcessId })
        $Processes | Where-Object { $_.Name -eq 'node.exe' -and [int]$_.ParentProcessId -in $Starters }
    }
    $Report.agentProcessChecks = [ordered]@{}
    function Start-AgentApp([string]$Label, [scriptblock]$Until, [int]$Seconds, [string]$Start) {
        if (@(Get-InstalledAgentProcesses).Count) { throw 'Agent process present before isolated start.' }
        $ObservedHosts = 0
        $Watch = [Diagnostics.Stopwatch]::StartNew()
        $App = [Diagnostics.Process]::Start([Diagnostics.ProcessStartInfo]@{ FileName = (Join-Path $InstallRoot 'FundsTrace.exe'); WorkingDirectory = $InstallRoot; UseShellExecute = $false; RedirectStandardOutput = $true })
        $Output = [pscustomobject]@{ Pending = $App.StandardOutput.ReadLineAsync() }
        try {
            while (-not (& $Until) -and $Watch.Elapsed.TotalSeconds -lt $Seconds -and -not $App.HasExited) {
                Start-Sleep -Milliseconds 500
                Read-AgentHostStarts $App.StandardOutput $Output $Start $Watch
            }
            Write-Host ("{0}: {1:N1} s" -f $Label, $Watch.Elapsed.TotalSeconds)
            if ($App.HasExited -and -not (& $Until)) { throw 'The installed app ended before its Agent panel start was checked.' }
            $ObservedHosts = @(Get-LiveAgentHosts $App.Id).Count
        } finally {
            $Deadline = [DateTime]::UtcNow.AddSeconds(60)
            while (-not $App.HasExited -and [DateTime]::UtcNow -lt $Deadline) {
                $App.Refresh(); [void]$App.CloseMainWindow(); Start-Sleep -Milliseconds 500
                Read-AgentHostStarts $App.StandardOutput $Output $Start $Watch
            }
            Read-AgentHostStarts $App.StandardOutput $Output $Start $Watch
            $Report.agentHostStarts = @($AgentHostStarts)
            # A runner has no local model: a Host start there reuses its composition check more readily than an installed
            # app whose model relay is on (its address is kept out of the check, but it is still another entry).
            $WithModel = @($AgentHostStarts | Where-Object { $_.timings.Contains('localModel') -and $_.timings['localModel'] -eq 1 }).Count
            $Report.agentHostStartsNote = $(if ($AgentHostStarts.Count -gt 0 -and $WithModel -eq 0) { 'No local model on this machine: these starts are optimistic for an installed app with its model.' } else { $null })
            if (-not $App.HasExited) { $script:TimedOutProcesses.Add($App); throw 'The installed app did not close after its Agent panel start.' }
            $ReleaseLimit = [DateTime]::UtcNow.AddSeconds(15)
            do {
                $RemainingHosts = @(Get-InstalledAgentProcesses).Count
                if ($RemainingHosts -eq 0) { break }
                Start-Sleep -Milliseconds 500
            } while ([DateTime]::UtcNow -lt $ReleaseLimit)
            $Report.agentProcessChecks[$Start] = [ordered]@{ directBeforeClose = $ObservedHosts; remaining = $RemainingHosts }
            if ($RemainingHosts) { throw 'A process of the installed Harness survived application close.' }
        }
    }
    Start-AgentApp 'Harness first-start unpack' { Test-Path -LiteralPath $UnpackMarker -PathType Leaf } 600 'first'
    if (-not (Test-Path -LiteralPath $UnpackMarker -PathType Leaf)) { throw 'The installed app did not unpack its Harness runtime.' }
    $UnpackMarkerWritten = (Get-Item -LiteralPath $UnpackMarker).LastWriteTimeUtc
    $Report.checks.harnessRuntimeUnpacked = 'passed'
    # A later start only checks the tree (a fresh unpack would delete the marker first and write it again).
    $Stage = 'harnessRuntimeKept'
    Start-AgentApp 'Harness later start (check only, fixed wait)' { $false } 45 'later'
    if (-not (Test-Path -LiteralPath $UnpackMarker -PathType Leaf) -or
        (Get-Item -LiteralPath $UnpackMarker).LastWriteTimeUtc -ne $UnpackMarkerWritten) { throw 'A later start unpacked the Harness runtime again.' }
    $Report.checks.harnessRuntimeKept = 'passed'
    if ($Report.agentProcessChecks.later.directBeforeClose -lt 1 -or
        -not @($AgentHostStarts | Where-Object { $_.start -eq 'later' -and $_.role -in 'settings','case' }).Count) {
        throw 'No live installed Agent Host was confirmed on the later start.'
    }
    $Report.checks.agentHostCleanup = 'passed'

    $Stage = 'runningAppReplacedInOneRun'
    # A user updating with FundsTrace open: one silent run of the installer must close the app and replace the
    # installation (a marker inside it is gone), not only close it and leave the old files for a second run.
    $RunningApp = [Diagnostics.Process]::Start([Diagnostics.ProcessStartInfo]@{ FileName = (Join-Path $InstallRoot 'FundsTrace.exe'); WorkingDirectory = $InstallRoot; UseShellExecute = $false })
    try {
        $Watch = [Diagnostics.Stopwatch]::StartNew()
        # Fully started, as a user's open app is: the window and its Agent Host up.
        while (-not $RunningApp.HasExited -and $Watch.Elapsed.TotalSeconds -lt 120 -and
            -not @(Get-InstalledAgentNodes | Where-Object { $_.ParentProcessId -eq $RunningApp.Id }).Count) { Start-Sleep -Milliseconds 500 }
        Start-Sleep -Seconds 5
        if ($RunningApp.HasExited) { throw 'The installed app ended before it was replaced while running.' }
        $RunningMarker = Join-Path $InstallRoot 'resources/running-replacement-marker.txt'
        [IO.File]::WriteAllText($RunningMarker, 'replace me')
        $Watch.Restart()
        try { Invoke-Nsis 'replacement over the running app' $InstallerPath '/S' }
        catch { $Report.runningReplacement = [ordered]@{ seconds = [math]::Round($Watch.Elapsed.TotalSeconds, 1); markerKept = (Test-Path -LiteralPath $RunningMarker); appExited = $RunningApp.HasExited }; throw 'One silent run over the running app did not replace the installation.' }
        $Report.runningReplacement = [ordered]@{ seconds = [math]::Round($Watch.Elapsed.TotalSeconds, 1); markerKept = (Test-Path -LiteralPath $RunningMarker); appExited = $RunningApp.HasExited }
        if ($Report.runningReplacement.markerKept) { throw 'One silent run over the running app left the old installation in place.' }
        if (-not $RunningApp.WaitForExit(30000)) { throw 'The running app did not close for its replacement.' }
    } finally {
        if (-not $RunningApp.HasExited) { $script:TimedOutProcesses.Add($RunningApp); [void]$RunningApp.CloseMainWindow() }
    }
    Assert-Installed $CurrentVersion
    Assert-InstalledResources
    Assert-Sentinel
    $Report.checks.runningAppReplacedInOneRun = 'passed'

    $Stage = 'installedApplicationStarted'
    $AppReportPath = Join-Path (Split-Path -Parent $ReportPath) 'native-installed-app-smoke.json'
    $AppScreenshotPath = Join-Path (Split-Path -Parent $ReportPath) 'native-installed-app.png'
    if ($NextInstaller) {
    if (-not $NextUnpacked -or -not $TrustedCertificateFixture) { throw 'Private update candidate or certificate fixture is missing.' }
    $ExpectedCaseId = (Get-Content -Raw -LiteralPath (Join-Path $CurrentFixture 'snapshot.json') | ConvertFrom-Json).emptyCaseId
    $AppJson = Invoke-Native -FileName (Join-Path $PSHOME 'pwsh.exe') -Arguments @(
        '-NoLogo','-NoProfile','-NonInteractive','-File',(Join-Path $PSScriptRoot 'test-windows-updater.ps1'),
        '-InstallRoot',$InstallRoot,'-NextInstaller',$NextInstaller,'-NextUnpacked',$NextUnpacked,
        '-ReportPath',$AppReportPath,'-ScreenshotPath',$AppScreenshotPath,'-TrustedCertificateFixture',$TrustedCertificateFixture,
        '-ExpectedCaseId',$ExpectedCaseId
    ) -Environment $ReportEnvironment -TimeoutSeconds 1800
    } else {
    $AppJson = Invoke-Native -FileName $NodeExe -Arguments @(
        (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs'), $InstallRoot,
        '--report', $AppReportPath, '--screenshot', $AppScreenshotPath
    ) -Environment $ReportEnvironment -TimeoutSeconds 360
    }
    $AppHelper = $AppJson | ConvertFrom-Json
    if ($AppHelper.status -cne 'passed') { throw 'Installed application did not reach a usable workspace.' }
    # The journey imports after the reinstall. Its checkpoint is mandatory
    # before verifying the private update or comparing the closed database.
    $CurrentSnapshot = Join-Path $CurrentFixture 'snapshot.json'
    if (-not (Get-Content -Raw -LiteralPath $CurrentSnapshot | ConvertFrom-Json).workbench.value.caseId) {
        throw 'Missing installed workbench checkpoint.'
    }
    foreach ($Name in @('installedExecutableStarted', 'authenticatedWorkspaceLoaded', 'nodeSelectionModuleLoaded',
        'installedStartupAnimationAndBounds',
        'installedPersistentCaptionStartup', 'installedPersistentCaptionZoomReloadAndNativeControls',
        'installedPersistentCaptionNavigation', 'installedAnalysisCaptionBoundToWindow',
        'activationFree', 'singleInstance', 'normalClose', 'backendReleasedAfterClose',
        'installedWorkspaceWindowIcon', 'installedAnalysisWindowIcon',
        'installedGraphModulesLoaded', 'installedCsvPreviewMapping', 'installedCsvCommittedExact',
        'installedQueryExact', 'installedFirstTrackExact', 'installedSecondTrackVisible',
        'installedAutomaticNodeLabelRecovery',
        'installedPartialViewportNodeLabels',
        'installedContextTrackedConsistent', 'installedNeighborhoodTrackVisible',
        'installedCanvasCloneExact', 'installedCanvasSaveRestoreTypes',
        'installedCanvasUndoRedoTypes', 'installedKeyboardUndoRedoOutsideGraph', 'installedCaseIsolationAndReturn', 'installedGraphScreenshot')) {
        if ($AppHelper.checks.$Name -isnot [bool] -or -not $AppHelper.checks.$Name) { throw 'Installed application did not satisfy its check.' }
    }
    $Report.checks.installedApplicationStarted = 'passed'
    $Report.checks.installedApplicationSingleInstance = 'passed'
    $Report.checks.installedApplicationNormalClose = 'passed'
    $Report.checks.installedGraphJourney = 'passed'
    if (-not $NextInstaller) {
        foreach ($Name in @('installedPresentationUserResize', 'installedPresentationMaximizedBeforeClose',
            'installedPresentationMaximizedAfterRelaunch', 'installedPresentationRestoredAfterRelaunch')) {
            if ($AppHelper.checks.$Name -isnot [bool] -or -not $AppHelper.checks.$Name) { throw 'Installed maximized window recovery did not satisfy its check.' }
        }
        $Report.checks.installedMaximizedWindowRecovery = 'passed'
    }
    if ($NextInstaller) {
        foreach ($Name in @('installedUpdateAvailableFromTrustedPrivateHttps','installedInterruptedUpdateRejected',
            'installedCorruptUpdateRejected','installedUpdateProgressAndReady','installedUpdateLaterRetainsApplication',
            'installedUpdateConfirmedRestart','installedUpdateAutoRelaunch','installedUpdateExactResources','installedUpdateRelaunchNormalClose')) {
            if ($AppHelper.checks.$Name -isnot [bool] -or -not $AppHelper.checks.$Name) { throw 'Installed update cycle did not satisfy its check.' }
        }
        foreach ($Name in @('requestSent','exited','processExitedZero','backendReleased')) {
            if ($AppHelper.updateRelaunchClose.$Name -isnot [bool] -or -not $AppHelper.updateRelaunchClose.$Name) {
                throw 'Updated client did not exit cleanly.'
            }
        }
        [void](Invoke-Compatibility 'check-prior' $UpgradeFixture)
        $AfterUpdate = Invoke-Compatibility $VerifyMode $UpgradeFixture
        foreach ($Property in $AfterUpdate.PSObject.Properties) { if ($Property.Value -isnot [bool] -or -not $Property.Value) { throw 'Native update changed existing synthetic case data.' } }
        $Report.inAppUpdateDataChecks = $AfterUpdate
        $Report.checks.installedInAppUpdate = 'passed'
    }

    # The installed backend received its model runtime, held it in its job and kept the server out of Windows Error
    # Reporting for this user; a real uninstall removes that exclusion.
    $Stage = 'installedModelRuntime'
    if ((Get-ItemProperty -LiteralPath $WerExclusions -Name $LlamaServerName -ErrorAction SilentlyContinue).$LlamaServerName -ne 1) {
        throw 'The installed backend did not prepare its local model runtime.'
    }
    $Stage = 'uninstallRegistrationRemoved'
    $UninstallPreferencesSha256 = Get-Sha256 $PreferenceFile
    $UninstallDatabaseSha256 = Get-Sha256 (Join-Path $DataDirectory 'fund.duckdb')
    $Traces = Test-ReviewTraces $ReviewSid
    if (-not ($Traces.container -and $Traces.crashExclusion)) { throw 'The review traces were gone before the uninstall.' }
    Invoke-Uninstall
    # Every file goes, including the Harness runtime's paths beyond MAX_PATH.
    if (Test-Path -LiteralPath (Join-Path $InstallRoot 'resources')) { throw 'Uninstall left installed resources behind.' }
    if (Test-Path -LiteralPath $UnpackRoot) { throw 'Uninstall left the unpacked runtime trees.' }
    if ($null -ne (Get-ItemProperty -LiteralPath $WerExclusions -Name $LlamaServerName -ErrorAction SilentlyContinue)) {
        throw 'Uninstall left the model server''s error-reporting exclusion.'
    }
    $MayHaveInstalled = $false
    $Report.checks.uninstallRegistrationRemoved = 'passed'
    $Report.checks.installedExecutableRemoved = 'passed'
    $Stage = 'reviewTracesRemoved'
    $Traces = Test-ReviewTraces $ReviewSid
    if ($Traces.container -or $Traces.crashExclusion -or $Traces.crashDumps) { throw 'Uninstall left the review container, its crash-report exclusion or its crash dumps.' }
    $Report.checks.reviewTracesRemoved = 'passed'
    $Stage = 'syntheticDataRetained'
    Assert-Sentinel
    $Stage = 'presentationPreferencesRetained'
    if ((Get-Sha256 $PreferenceFile) -cne $UninstallPreferencesSha256) { throw 'Uninstall changed retained presentation preferences.' }
    $Report.checks.presentationPreferencesRetained = 'passed'
    $Stage = 'syntheticDataRetained'
    if ((Get-Sha256 (Join-Path $DataDirectory 'fund.duckdb')) -cne $UninstallDatabaseSha256) {
        throw 'Uninstall changed the closed current library, including imported cases.'
    }
    # The data is the user's and must survive the uninstall, but the installed app ran in between: after an upgrade
    # it re-reads retained originals as a new revision (P5, app/services/upgrade_reread.py), which gives the same rows
    # new flow ids and remaps tracking and canvas edges to them. So the facts, batches, tracking, canvases, main
    # accounts, identities and originals are compared through each row's transaction number, not raw ids. A failure
    # prints only a fixed check label (no data or paths).
    $VerifyCode = @'
import csv
import os
import hashlib
import json
import re
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import duckdb

def check(label, condition):
    if not condition:
        sys.stderr.write(f"Retention check failed at {label}.\n")
        sys.exit(1)

def verify():
    source = Path(os.environ["FUND_DATA_DIR"])
    fixture = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    check("no-license", not (source / "license.dat").exists())
    connection = duckdb.connect(str(source / "fund.duckdb"), read_only=True,
                                config={"disabled_optimizers": "statistics_propagation"})
    try:
        cases = connection.execute("select id,name from cases").fetchall()
        empty = int(fixture["emptyCaseId"])
        for cid, name in [(1, "默认案件"), (empty, "SYN prior installer lifecycle case"),
                          (int(fixture["original"]["caseId"]), "SYN prior compatibility populated case"),
                          (int(fixture["isolated"]["caseId"]), "SYN prior compatibility isolated case")]:
            check("case-identity", [row for row in cases if row[0] == cid or row[1] == name] == [(cid, name)])
        created = connection.execute("select created_at from cases where id=1").fetchone()[0]
        check("case-identity", created is not None and fixture.get("defaultCase") ==
              dict(id="1", name="默认案件", created_at=created.isoformat(sep=" ")))
        # Check the underlying rows too: a zero projection cannot rule out
        # excluded entries, detached receipts or a saved selection.
        for table in ("flows", "batches", "import_sessions", "import_sources", "import_source_operations",
                      "import_members", "import_records", "flow_sources", "main_accounts", "account_ids",
                      "tracked_flows", "canvases"):
            check("empty-case", not connection.execute(
                f"select 1 from {table} where case_id in (1, ?) limit 1", [empty]).fetchall())
        names = {name for _, name in cases}
        restored = []
        workbench = []
        if sys.argv[2] == "prior":
            check("prior-cases", names == {"默认案件", "SYN prior installer lifecycle case",
                  "SYN prior compatibility populated case", "SYN prior compatibility isolated case"})
        else:
            if sys.argv[2] == "current":
                saved = fixture.get("workbench") or {}
                check("workbench-checkpoint", saved.get("value") and saved.get("source"))
                value, seed = saved["value"], saved["source"]
                cid, name = int(value["caseId"]), "SYN current installer lifecycle case"
                check("case-identity", [row for row in cases if row[0] == cid or row[1] == name] == [(cid, name)]
                      and seed["caseId"] == value["caseId"])
                workbench.append(value)
            restored = json.loads(Path(sys.argv[1]).with_name("restored.json").read_text(encoding="utf-8"))
            prefix = "SYN prior compatibility populated case(导入"
            actual = connection.execute("select id,name from cases where starts_with(name,?) order by id", [prefix]).fetchall()
            expected = [(int(item["caseId"]), f"{prefix}{i})") for i, item in enumerate(restored, 1)]
            check("restored-cases", bool(restored) and actual == expected)
        fields = ("id", "case_id", "batch_id", "trade_no", "trade_time", "payer_name", "payer_account", "payer_bank",
                  "payee_name", "payee_account", "payee_bank", "amount", "balance", "currency", "summary",
                  "channel", "self_account", "self_name")
        facts = [key for key in fields if key not in ("id", "batch_id")]
        def wire(value, key):
            if key in ("id", "case_id", "batch_id"):
                return None if value is None else str(value)
            if key in ("amount", "balance"):
                return None if value is None else format(value, ".2f")
            if key == "trade_time":
                return value.isoformat(sep=" ") if isinstance(value, datetime) else value
            return value or ""
        def normalized(snapshot, trade_by_id):
            value = json.loads(json.dumps(snapshot))
            for edge in value.get("edges", []) if isinstance(value, dict) else []:
                data = edge.get("data") if isinstance(edge, dict) else None
                if isinstance(data, dict) and isinstance(data.get("ids"), list):
                    check("canvas-edge-flows", all(str(item) in trade_by_id for item in data["ids"]))
                    data["ids"] = sorted(trade_by_id[str(item)] for item in data["ids"])
            return value
        def original_bytes(source_id, sha256):
            check("original-path", re.fullmatch(r"[0-9a-f]{32}", source_id) is not None)
            original = source / "uploads" / (source_id + ".csv")
            check("original-kept", original.is_file() and not original.is_symlink() and original.resolve().is_relative_to(source.resolve()))
            content = original.read_bytes()
            check("original-bytes", hashlib.sha256(content).hexdigest() == sha256)
            return content
        def registration(cid, source_id, batch_id, package, sha, size, filename, header, records, *, retired=False):
            count = len(records)
            gui = filename == "synthetic-installed-chain.csv"
            profile = "funds-trace-table-v69"
            key = [cid, source_id]
            registered = connection.execute("""select origin,filename,sha256,size_bytes,row_kind,sheet,parser_version
                from import_sources where case_id=? and source_id=?""", key).fetchall()
            check("source-registration", registered == [
                ("package" if package else "upload", filename, sha, size, "table_record", "", profile)])
            members = connection.execute("""select member_path,role,sha256,size_bytes,encoding,row_count
                from import_members where case_id=? and source_id=?""", key).fetchall()
            check("source-member", members == [("table.csv", "table", sha, size, "utf-8-sig", count)])
            sessions = connection.execute("""select surface,filename,suffix,sha256,size_bytes,stage,source_state,
                json_extract_string(request_json,'$._table_profile'),mode,result_json
                from import_sessions where case_id=? and import_id=?""", key).fetchall()
            receipts = []
            if package:
                check("package-session", not sessions)
            else:
                check("upload-session", len(sessions) == 1 and sessions[0][:-1] ==
                      ("v1", filename, ".csv", sha, size, "done", "retained", profile, "A"))
                receipts.append((source_id, sessions[0][-1], False))
                if not retired:
                    # P5 undo leaves a history-only receipt with no batch or journal.
                    receipts.extend(connection.execute("""select import_id,result_json,true from import_sessions
                        where case_id=? and json_extract_string(request_json,'$._upgrade_reverted')='true'""",
                        [cid]).fetchall())
            for import_id, raw, reverted in receipts:
                receipt = json.loads(raw or "{}")
                summary = receipt.get("table_summary") or {}
                if reverted:
                    check("upload-session", import_id != source_id and receipt.get("batch_id") != batch_id)
                else:
                    check("upload-session", receipt.get("batch_id") == batch_id)
                check("upload-session", receipt.get("source_id") == import_id
                      and summary.get("profile") == profile and summary.get("members") == [
                          dict(member_path="table.csv", role="table", sha256=sha, size_bytes=size,
                               encoding="utf-8-sig", row_count=count)])
                # These CSVs have no duplicate, skipped, cancelled or excluded rows.
                totals = {}
                for cells in records:
                    currency = cells[-2]
                    totals[currency] = totals.get(currency, Decimal(0)) + Decimal(cells[6])
                check("receipt-amounts", summary.get("currency_totals") ==
                      {currency: format(value, ".2f") for currency, value in totals.items()})
                def counts(actual, expected):
                    return all(type(actual.get(k)) is int and actual[k] == n for k, n in expected.items())
                check("receipt-counts", receipt.get("feedback") is None
                      and counts(receipt, dict(total=count, ok=count, skipped=0, rows_dup=0))
                      and counts(summary, dict(record_total=count, accepted=count, effective_added=count,
                                 cancelled=0, excluded_flows=0, unresolved=0, non_monetary=0, non_transaction=0, auxiliary=0))
                      and summary.get("reason_counts") == {"transaction_valid": count})
                roles = ["trade_no", "trade_time", "payer_name", "payer_account", "payee_name", "payee_account",
                         "amount", *([] if gui else ["balance"]), "currency", "summary"]
                check("source-columns", [(item["member_path"], item["header_row"], item["column_index"],
                      item["column"], item["field"], item.get("unit"), item.get("unit_factor"))
                      for item in summary.get("mapping_evidence", [])]
                      == [("table.csv", "1", str(i), name, field, "元/默认基础单位", "1")
                          for i, (name, field) in enumerate(zip(header, roles, strict=True), 1)])
            journal = connection.execute("""select record_no,member_path,source_row,disposition,reason_code,record_key,
                json_extract_string(details_json,'$.sheet'),json_extract_string(details_json,'$.source_row'),details_json
                from import_records where case_id=? and source_id=? order by record_no""", key).fetchall()
            disposition = ("removed", "flow_deleted") if retired else ("imported", "transaction_valid")
            check("source-journal", len(journal) == len(records))
            for i, record in enumerate(journal, 1):
                physical = i + 1
                identity = json.dumps(["funds-trace-table-v5", "table.csv", sha, physical], separators=(",", ":"))
                check("source-journal", record[:-1] == (i, "table.csv", physical, *disposition,
                      hashlib.sha256(identity.encode()).hexdigest(), "", str(physical)))
                details = json.loads(record[-1])
                cells = records[i-1]
                number, time = cells[:2]
                values = [*cells[:4], "", *cells[4:6], "", cells[6], None if gui else cells[7] or None, *cells[-2:], ""]
                encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
                check("source-amount", details.get("financial_effect") == "source_reported"
                      and details.get("flow_sha256") == hashlib.sha256(encoded).hexdigest())
                excerpts = json.loads(details.get("source_field_evidence", "null"))
                clock = json.loads(details.get("source_time_evidence", "null"))
                check("source-fields", not details.get("source_field_evidence_limited") and
                      excerpts == [dict(field="trade_no", role="trade_no", column=header[0], column_index=1, raw=number)]
                      and type(excerpts[0]["column_index"]) is int)
                check("source-time", not details.get("source_time_evidence_limited") and
                      clock == dict(policy="source-time-roles-v1", ordinary_time_role="transaction", values=[
                          dict(role="transaction", column=header[1], column_index=2, raw=time, wall_clock=time,
                               offset=None, utc=None, basis="source_wall_clock")])
                      and type(clock["values"][0]["column_index"]) is int)
        seeds = {item["caseId"]: item for item in fixture["sources"]}
        check("original-cases", len(fixture["sources"]) == 2 and
              set(seeds) == {fixture["original"]["caseId"], fixture["isolated"]["caseId"]})
        if workbench:
            seeds[workbench[0]["caseId"]] = fixture["workbench"]["source"]
        for previous in (fixture["original"], fixture["isolated"], *restored, *workbench):
            cid = int(previous["caseId"])
            rows = [{key: wire(value, key) for key, value in zip(fields, row)} for row in connection.execute(
                "select " + ",".join(fields) + " from flows where case_id=? order by trade_no", [cid]).fetchall()]
            before = {row["trade_no"]: row for row in previous["rows"]}
            after = {row["trade_no"]: row for row in rows}
            check("flow-numbers-unique", len(before) == len(previous["rows"]) and len(after) == len(rows))
            check("flows-retained", sorted(after) == sorted(before))
            check("flow-facts", all({key: after[trade][key] for key in facts} == {key: before[trade][key] for key in facts} for trade in before))
            # Same batches: rows that shared one before share one now.
            batches = {}
            for trade in before:
                batches.setdefault(before[trade]["batch_id"], set()).add(after[trade]["batch_id"])
            check("flow-batches", all(len(found) == 1 and None not in found for found in batches.values())
                  and len({next(iter(found)) for found in batches.values()}) == len(batches))
            # A package has the populated seed's journal but no uploaded file.
            # P5 keeps the original upload and may assign a new active source.
            package = previous in restored
            seed = seeds[fixture["original"]["caseId"] if package else previous["caseId"]]
            check("original-path", seed["relative"] == "uploads/" + seed["sourceId"] + ".csv")
            content = original_bytes(seed["sourceId"], seed["sha256"])
            header, *records = csv.reader(content.decode("utf-8-sig").splitlines())
            gui = previous in workbench
            filename = "synthetic-installed-chain.csv" if gui else "synthetic-prior-compatibility.csv"
            check("source-columns", header[:2] == ["交易流水号", "交易时间"])
            if gui:
                check("workbench-rows", [(row[0], row[6], row[7]) for row in records] == [
                    ("SYN-INST-1", "12345678901234.01", "CNY"), ("SYN-INST-2", "0.02", "CNY"),
                    ("SYN-INST-3", "345.67", "CNY")])
            check("source-facts", [(row["trade_no"], row["trade_time"], row["payer_name"], row["payer_account"],
                  row["payee_name"], row["payee_account"], row["amount"], row["balance"], row["currency"], row["summary"])
                  for row in rows] == [(*row[:7], None if gui else row[7] or None, *row[-2:]) for row in records])
            linked = connection.execute("""
                select f.trade_no, x.source_row, x.disposition, b.id, x.source_id
                from flow_sources x left join flows f on x.case_id=f.case_id and x.flow_id=f.id
                left join import_source_operations o on o.case_id=x.case_id and o.source_id=x.source_id
                  and o.batch_id=f.batch_id and o.active
                left join batches b on b.case_id=x.case_id and b.id=o.batch_id
                where x.case_id=? order by f.trade_no""", [cid]).fetchall()
            check("package-sources" if package else "upload-sources",
                  len({row[-1] for row in linked}) == 1 and [row[:-1] for row in linked] == [
                      (row[0], i, "imported", int(after[row[0]]["batch_id"])) for i, row in enumerate(records, 1)])
            active_id = linked[0][-1]
            batch_id = rows[0]["batch_id"]
            active = connection.execute("""select source_id,cast(batch_id as varchar) from import_source_operations
                where case_id=? and active""", [cid]).fetchall()
            check("active-operation", active == [(active_id, batch_id)])
            batch = connection.execute("""select cast(id as varchar),filename,mode,rows_total,rows_imported,
                rows_skipped,rows_dup from batches where case_id=?""", [cid]).fetchall()
            check("batch-facts", batch == [(batch_id, filename, "A", len(records), len(records), 0, 0)])
            registration(cid, active_id, batch_id, package, seed["sha256"], len(content), filename, header, records)
            if not package and active_id != seed["sourceId"]:
                original_bytes(active_id, seed["sha256"])
                # P5 retires the old operation, but keeps its original upload and receipt.
                old_batch = previous["rows"][0]["batch_id"]
                retired = connection.execute("""select cast(batch_id as varchar),active from import_source_operations
                    where case_id=? and source_id=?""", [cid, seed["sourceId"]]).fetchall()
                check("retired-operation", old_batch != batch_id and retired == [(old_batch, False)])
                registration(cid, seed["sourceId"], old_batch, False, seed["sha256"], len(content),
                             filename, header, records, retired=True)
            new_id = {before[trade]["id"]: after[trade]["id"] for trade in before}
            trade_before = {row["id"]: row["trade_no"] for row in previous["rows"]}
            trade_after = {row["id"]: row["trade_no"] for row in rows}
            tracked = lambda canvas: sorted(str(row[0]) for row in connection.execute(
                "select flow_id from tracked_flows where case_id=? and canvas_id=?", [cid, canvas]).fetchall())
            check("tracking-default", tracked(0) == sorted(new_id[item] for item in previous["defaultTrackedIds"]))
            canvases = connection.execute("select id,name,snapshot from canvases where case_id=? order by cast(id as varchar)", [cid]).fetchall()
            if gui:
                check("workbench-canvas", len(canvases) == 1 and canvases[0][1] == "SYN installed saved graph"
                      and tracked(0) == tracked(canvases[0][0]) == sorted(trade_after))
            check("canvases", [(str(row[0]), row[1]) for row in canvases] == [(item["id"], item["name"]) for item in previous["canvases"]])
            for row, item in zip(canvases, previous["canvases"]):
                check("canvas-snapshot", normalized(json.loads(row[2]), trade_after) == normalized(item["snapshot"], trade_before))
                check("canvas-tracking", tracked(row[0]) == sorted(new_id[flow] for flow in item["trackedIds"]))
            mains = connection.execute("select account,name,source from main_accounts where case_id=? order by marked_at,account", [cid]).fetchall()
            check("main-accounts", [dict(zip(("account", "name", "source"), row)) for row in mains] == previous["mains"])
            identities = connection.execute("select account,id_no from account_ids where case_id=? order by account", [cid]).fetchall()
            check("identities", [dict(zip(("account", "id_no"), row)) for row in identities] == previous["identities"])
    finally:
        connection.close()

try:
    verify()
except Exception:
    # An unexpected shape (a missing key, an unreadable database) still names a fixed label, never the exception.
    sys.stderr.write("Retention check failed at unexpected-error.\n")
    sys.exit(1)
'@
    [void](Invoke-Native -FileName $PythonExe -Arguments @('-c', $VerifyCode, (Join-Path $CurrentFixture 'snapshot.json'), 'current') -Environment $PythonEnvironment -TimeoutSeconds 60)
    if (-not $FreshInstallOnly) {
        [void](Invoke-Compatibility 'check-prior' $UpgradeFixture)
        $PythonEnvironment.FUND_DATA_DIR = Join-Path $UpgradeFixture 'prior-copy'
        [void](Invoke-Native -FileName $PythonExe -Arguments @('-c', $VerifyCode, (Join-Path $UpgradeFixture 'snapshot.json'), 'copy') -Environment $PythonEnvironment -TimeoutSeconds 60)
        $PythonEnvironment.FUND_DATA_DIR = $PriorDirectory
        [void](Invoke-Native -FileName $PythonExe -Arguments @('-c', $VerifyCode, (Join-Path $UpgradeFixture 'snapshot.json'), 'prior') -Environment $PythonEnvironment -TimeoutSeconds 60)
        $Report.checks.priorLibraryRetained = 'passed'
    }
    $Report.checks.syntheticDataRetained = 'passed'
    }
} catch {
    $Failed = $true
    $Report.failedCheck = $Stage
    $Report.failureType = $_.Exception.GetType().FullName
    $Report.failureId = $(if ($_.FullyQualifiedErrorId -cmatch '\A[A-Za-z0-9_.,:+-]{1,120}\z') { $_.FullyQualifiedErrorId } else { 'UNCLASSIFIED' })
    $Report.failedNativeStep = $script:NativeStep
    $Report.nativeDiagnostic = $script:NativeDiagnostic
    # The installed-app helper names its own failed check and failure kind in its report; carry those fixed enums
    # (never messages or paths) so the log says which check failed instead of only UNCLASSIFIED.
    if ($Stage -ceq 'installedApplicationStarted' -and $AppReportPath -and (Test-Path -LiteralPath $AppReportPath)) {
        # Strict mode: a property the helper did not write is read as absent, never as an error.
        $HelperField = {
            param($Object, [string[]]$Path)
            $Value = $Object
            foreach ($Name in $Path) {
                if ($null -eq $Value) { return $null }
                $Property = $Value.PSObject.Properties[$Name]
                if ($null -eq $Property) { return $null }
                $Value = $Property.Value
            }
            if ($null -eq $Value) { return $null }
            return [string]$Value
        }
        try {
            $Helper = Get-Content -LiteralPath $AppReportPath -Raw | ConvertFrom-Json
            $Value = & $HelperField $Helper @('failedCheck')
            if ($Value -cmatch '\A[A-Za-z0-9_]{1,80}\z') { $Report.helperFailedCheck = $Value }
            $Value = & $HelperField $Helper @('failureDetail', 'step')
            if (-not $Value -and $Report.helperFailedCheck -ceq 'installedReactWorkspaceOpened') { $Value = & $HelperField $Helper @('workspaceEntryStep') }
            if ($Value -cmatch '\A[a-z0-9-]{1,40}\z') { $Report.helperFailedStep = $Value }
            $Value = & $HelperField $Helper @('failure', 'kind')
            if ($Value -cmatch '\A[A-Za-z0-9_]{1,40}\z') { $Report.helperFailureKind = $Value }
            # The journey classifies its own failures and names the line of the assertion that failed.
            $Value = & $HelperField $Helper @('failureDetail', 'kind')
            if ($Value -cmatch '\A[A-Za-z0-9_]{1,40}\z') { $Report.helperFailureKind = $Value }
            $Value = & $HelperField $Helper @('failureDetail', 'assertionLocation', 'line')
            if ($Value -cmatch '\A[0-9]{1,6}\z') { $Report.helperFailedLine = $Value }
        } catch {
            if (-not $Report.helperFailedCheck) { $Report.helperFailedCheck = 'unreadable-helper-report' }
        }
    }
    # Every step's own failure says what went wrong: the script's fixed messages pass; anything that could carry a
    # path, data or a system message (a separator, colon or other character outside this set) is left out. Fixed
    # identifiers such as INSTALL_VERSION_MISMATCH pass too.
    $FailureMessage = [string]$_.Exception.Message
    if ($FailureMessage -cmatch '\A[A-Za-z0-9 _.,''()+-]{1,160}\z') { $Report.failureReason = $FailureMessage }
    $NativeException = $_.Exception
    while ($null -ne $NativeException) {
        if ($NativeException -is [System.ComponentModel.Win32Exception]) {
            $Report.nativeErrorCode = $NativeException.NativeErrorCode
            break
        }
        $NativeException = $NativeException.InnerException
    }
    if ($Report.checks.Contains($Stage)) { $Report.checks[$Stage] = 'failed' }
} finally {
    try {
        # Always attempt normal uninstall of this test's own installation, including on failure.
        if ($MayHaveInstalled -and $null -ne $InstallRoot) {
            if (Test-Path -LiteralPath (Join-Path $InstallRoot 'Uninstall FundsTrace.exe') -PathType Leaf) { Invoke-Uninstall }
            elseif (-not (Test-Removed)) { throw 'Partial installation needs normal cleanup.' }
        }
        if ($null -ne $ReviewSid) {
            $Traces = Test-ReviewTraces $ReviewSid
            # A run that failed before its own uninstall step still shows what the cleanup uninstall left.
            $Report.reviewTracesAfterCleanup = $Traces
            if ($Traces.container -or $Traces.crashExclusion) { Remove-ReviewTraces $ReviewSid }
        }
        foreach ($Process in $script:TimedOutProcesses) {
            if (-not $Process.HasExited) { throw 'Owned timed-out process is still running.' }
            $Process.Dispose()
        }
        if ($OwnTemporary -and -not (Test-Removed)) { throw 'Installed state remains after cleanup.' }
        if ($OwnUserData -and (Test-Path -LiteralPath $UserRoot)) {
            if (((Get-Item -LiteralPath $UserRoot).Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Owned data root changed.' }
            Remove-Item -LiteralPath $UserRoot -Recurse -Force
        }
        if ($OwnTemporary -and (Test-Path -LiteralPath $TemporaryRoot)) { Remove-Item -LiteralPath $TemporaryRoot -Recurse -Force }
        $Report.checks.cleanup = 'passed'
    } catch {
        $Failed = $true; $Report.checks.cleanup = 'failed'
        if ($null -eq $Report.failedCheck) { $Report.failedCheck = 'cleanup' }
    }
    $Report.status = $(if ($Failed) { 'failed' } elseif ($PreflightOnly) { 'preflight-passed' } else { 'passed' })
    if ($ReportReady) {
        try { $Report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $ReportPath -Encoding utf8 }
        catch { $Failed = $true }
    }
}
if ($Failed) {
    $HelperNote = if ($Report.helperFailedCheck) { ", helper check $($Report.helperFailedCheck)$(if ($Report.helperFailedStep) { " step $($Report.helperFailedStep)" }) kind $($Report.helperFailureKind)$(if ($Report.helperFailedLine) { " at installed-graph-journey.cjs line $($Report.helperFailedLine)" })" } else { '' }
    [Console]::Error.WriteLine("Installer lifecycle failed at $($Report.failedCheck): $($Report.failureReason)$(if ($Report.nativeDiagnostic) { " [$($Report.nativeDiagnostic)]" })$HelperNote, native step $($Report.failedNativeStep), type $($Report.failureType), id $($Report.failureId), native error $($Report.nativeErrorCode).")
    exit 1
}
if ($PreflightOnly) { Write-Host 'Native installer preflight passed; no installation was attempted.' }
elseif ($FreshInstallOnly) { Write-Host 'Native fresh installer lifecycle passed: first normal empty GUI before current-backend fixture, formats, reinstall and uninstall retention.' }
else { Write-Host "Native installer lifecycle passed: pinned $($Baseline.prior.version) to $CurrentVersion upgrade, obsolete-file removal, preferences, same-version reinstall, case compatibility, installed application startup/single-instance/close, activation-free data, EOF and uninstall retention. Win10/11 interactive acceptance remains separate." }
exit 0
