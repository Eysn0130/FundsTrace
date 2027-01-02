#Requires -Version 7.0
param([string]$InstallRoot,
    [string]$NextInstaller,
    [string]$NextUnpacked,
    [Parameter(Mandatory=$true)][string]$ReportPath,
    [string]$ScreenshotPath,
    [string]$TrustedCertificateFixture,
    [string]$ExpectedCaseId,
    [switch]$PrepareOnly)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
trap {
    if ($IsWindows -and $env:GITHUB_ACTIONS -ceq 'true' -and [IO.Path]::IsPathRooted($ReportPath)) {
        @{ status='failed'; failedCheck='privateFixturePreflight'; failureType=$_.Exception.GetType().FullName;
            failureLine=$_.InvocationInfo.ScriptLineNumber } | ConvertTo-Json | Set-Content -LiteralPath $ReportPath -Encoding utf8
    }
    [Console]::Error.WriteLine('Native update cycle failed at privateFixturePreflight.')
    exit 1
}
if (-not $IsWindows -or $env:GITHUB_ACTIONS -cne 'true' -or $env:CI -cne 'true') { throw 'Disposable Windows CI only.' }
$ProjectRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'windows-update-certificate.ps1')
function Write-PreparationStage([string]$Name) {
    @{status='running'; stage=$Name} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path (Split-Path -Parent $ReportPath) 'native-update-preparation.json') -Encoding utf8
}
if (-not [IO.Path]::IsPathRooted($ReportPath)) { throw 'Absolute CI report path required.' }
if (-not $PrepareOnly) {
if ($ExpectedCaseId -cnotmatch '^[1-9][0-9]*$') { throw 'Expected synthetic case identity required.' }
$UserRoot = Join-Path ([Environment]::GetFolderPath('ApplicationData')) 'FundsTrace'
if ([IO.File]::ReadAllText((Join-Path $UserRoot 'installer-lifecycle-sentinel.txt')) -cne "FundsTrace synthetic installer lifecycle v1`n") {
    throw 'Synthetic installation ownership is required.'
}
foreach ($Value in @($InstallRoot,$NextInstaller,$NextUnpacked,$ReportPath,$ScreenshotPath,$TrustedCertificateFixture)) {
    if (-not [IO.Path]::IsPathRooted($Value)) { throw 'Absolute CI fixture paths required.' }
}
}
$Version = (Get-Content -Raw (Join-Path $ProjectRoot 'desktop/package.json') | ConvertFrom-Json).version
$Parts = $Version.Split('.')
$NextVersion = "$($Parts[0]).$($Parts[1]).$([int]$Parts[2] + 1)"
if (-not $PrepareOnly) {
$PrivateVersion = [Diagnostics.FileVersionInfo]::GetVersionInfo((Join-Path $NextUnpacked 'FundsTrace.exe')).ProductVersion
if (($PrivateVersion.Split('.')[0..2] -join '.') -cne $NextVersion) {
    throw 'Private fixture version mismatch.'
}
}
$FixtureRoot = Join-Path ([IO.Path]::GetTempPath()) ('FundsTrace private updater ' + [guid]::NewGuid().ToString('N'))
$PreparedCertificate = $null; $Report = $null; $Failed = $false; $Relaunched = $null
$WorkspaceProbe = $null
$Stage = 'privateCertificate'
try {
    [void](New-Item -ItemType Directory -Path $FixtureRoot)
    if ($PrepareOnly) {
        $PreparedCertificate = New-FundsTraceUpdateCertificate (Join-Path $FixtureRoot 'crypto') { param($name) Write-PreparationStage $name }
        $Report=@{status='passed';checks=@{certificatePrepared=$true}}
    } else {
    $SharedCertificate = Get-Content -Raw -LiteralPath $TrustedCertificateFixture | ConvertFrom-Json
    $Fixture = Join-Path $FixtureRoot 'fixture.json'
    @{ version=$NextVersion; installer=$NextInstaller; pfx=$SharedCertificate.pfx; passphrase=$SharedCertificate.passphrase } |
        ConvertTo-Json | Set-Content -LiteralPath $Fixture -Encoding utf8
    $Stage = 'installedUpdateJourney'
    # The Node child writes its own identity. Preserve it through the wrapper's final rewrite.
    $ExpectedLifecycle = $env:FUNDS_TRACE_INSTALL_LIFECYCLE | ConvertFrom-Json -AsHashtable
    Write-PreparationStage 'installedUpdateJourney'
    $Output = & node.exe (Join-Path $ProjectRoot 'desktop/tests/installed-app-smoke.cjs') $InstallRoot `
        --report $ReportPath --screenshot $ScreenshotPath --update-fixture $Fixture
    if ($LASTEXITCODE -ne 0) { throw 'Installed update journey failed.' }
    $Report = ($Output -join "`n") | ConvertFrom-Json -AsHashtable
    foreach ($Key in $ExpectedLifecycle.Keys) {
        if ($Report.lifecycle[$Key] -cne $ExpectedLifecycle[$Key]) { throw 'Update lifecycle identity differs.' }
    }
    if ($Report.status -cne 'passed' -or $Report.updateCycle.nextVersion -cne $NextVersion) { throw 'Update report mismatch.' }
    $Stage = 'automaticRelaunch'
    $Executable = [IO.Path]::GetFullPath((Join-Path $InstallRoot 'FundsTrace.exe'))
    $QueryPath = $Executable.Replace('\','\\').Replace("'","\'")
    # A full silent replacement takes ~4 minutes on GitHub machines until the runtime ships archived.
    $Deadline = [DateTime]::UtcNow.AddSeconds(600)
    do {
        $Registration = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -ErrorAction SilentlyContinue
        $InstalledVersion = $(if ($null -ne $Registration) { [string]$Registration.DisplayVersion } else { '' })
        if ($InstalledVersion -ceq $NextVersion) {
            foreach ($Owned in @(Get-CimInstance Win32_Process -Filter "ExecutablePath='$QueryPath'")) {
                $Process = Get-Process -Id $Owned.ProcessId -ErrorAction SilentlyContinue
                if ($null -ne $Process -and $Process.MainWindowHandle -ne [IntPtr]::Zero -and
                    $Process.MainWindowTitle -ceq '循迹 FundsTrace' -and $Process.Path -ieq $Executable -and
                    $Process.SessionId -eq [Diagnostics.Process]::GetCurrentProcess().SessionId) { $Relaunched = $Process; break }
            }
        }
        if ($null -eq $Relaunched) { Start-Sleep -Milliseconds 200 }
    } while ($null -eq $Relaunched -and [DateTime]::UtcNow -lt $Deadline)
    if ($null -eq $Relaunched) { throw 'Updated application did not automatically reopen.' }
    $Stage = 'updatedInstalledResources'
    foreach ($Relative in @('FundsTrace.exe','resources/app.asar','resources/backend/build-manifest.json','resources/backend/funds-trace-backend.exe')) {
        if ((Get-FileHash -LiteralPath (Join-Path $InstallRoot $Relative)).Hash -cne (Get-FileHash -LiteralPath (Join-Path $NextUnpacked $Relative)).Hash) {
            throw 'Installed update differs from the private candidate.'
        }
    }
    $Stage = 'updatedWorkspace'
    . (Join-Path $ProjectRoot 'desktop/tests/installed-update-relaunch.ps1')
    $WorkspaceProbe = @{step='window-identity'}
    $ReadyWindow = $Relaunched.MainWindowHandle
    $UpdatedBackend = Wait-UpdatedWorkspace $Relaunched $InstallRoot $UserRoot $ExpectedCaseId 'SYN prior installer lifecycle case' -Probe $WorkspaceProbe
    $Report.checks['installedUpdateAutoRelaunch'] = $true
    $Report.checks['installedUpdateExactResources'] = $true
    $Stage = 'updatedNormalClose'
    Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class FundsTracePrivateUpdateWindowState {
  [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr window);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr window);
}
'@
    # MainWindowHandle is cached by Process. Re-read it after resource checking,
    # before sending a normal close to the current native caption.
    $Relaunched.Refresh()
    $Report.updateRelaunchClose = [ordered]@{ windowPresent=($Relaunched.MainWindowHandle -ne [IntPtr]::Zero)
        workspaceTitle=($Relaunched.MainWindowTitle -ceq '循迹 FundsTrace')
        windowEnabled=[FundsTracePrivateUpdateWindowState]::IsWindowEnabled($Relaunched.MainWindowHandle)
        windowVisible=[FundsTracePrivateUpdateWindowState]::IsWindowVisible($Relaunched.MainWindowHandle)
        responding=$Relaunched.Responding; requestSent=$false; exited=$false }
    if (-not ($Report.updateRelaunchClose.windowPresent -and $Report.updateRelaunchClose.workspaceTitle -and
        $Report.updateRelaunchClose.windowEnabled -and $Report.updateRelaunchClose.windowVisible -and
        $Report.updateRelaunchClose.responding) -or $UpdatedBackend.HasExited -or
        $Relaunched.MainWindowHandle -ne $ReadyWindow) {
        throw 'Updated workspace changed before close.'
    }
    $Report.updateRelaunchClose.requestSent = $Relaunched.CloseMainWindow()
    if (-not $Report.updateRelaunchClose.requestSent) { throw 'Updated application did not accept a normal close request.' }
    $Report.updateRelaunchClose.exited = $Relaunched.WaitForExit(30000)
    if (-not $Report.updateRelaunchClose.exited) { throw 'Updated application did not finish its normal close.' }
    Assert-UpdatedExit $Relaunched $UpdatedBackend $InstallRoot
    $Report.updateRelaunchClose.processExitedZero = $true
    $Report.updateRelaunchClose.backendReleased = $true
    $Report.checks['installedUpdateRelaunchNormalClose'] = $true
    }
} catch {
    $Failed = $true
    if ($null -eq $Report -and (Test-Path -LiteralPath $ReportPath)) { $Report = Get-Content -Raw -LiteralPath $ReportPath | ConvertFrom-Json -AsHashtable }
    if ($null -eq $Report) { $Report=@{ status='failed'; failedCheck=$Stage } }
    if ($Report.status -cne 'failed') { $Report.status='failed'; $Report.failedCheck=$Stage }
    $Report['wrapperFailedCheck']=$Stage
    $Report['failureLine']=$_.InvocationInfo.ScriptLineNumber
    if ($Stage -ceq 'updatedWorkspace') {
        # Even a syntactically simple PowerShell error ID can contain the thrown text.
        $Report['failureType'] = 'UNCLASSIFIED'
        foreach ($Type in @('System.Management.Automation.RuntimeException', 'System.Management.Automation.MethodInvocationException',
                            'System.Management.Automation.CmdletInvocationException', 'System.Management.Automation.ItemNotFoundException')) {
            if ($Type -ceq $_.Exception.GetType().FullName) { $Report['failureType'] = $Type }
        }
        if ($null -ne $WorkspaceProbe) {
            $Report['failureDetail'] = Get-UpdatedWorkspaceFailure $WorkspaceProbe
        } else {
            $Report['failureDetail'] = @{kind='WORKSPACE_ERROR'; step='probe-load'}
        }
        $Report['failureId'] = $Report.failureDetail.kind
    } else {
        $Report['failureType']=$_.Exception.GetType().FullName
        $Report['failureId']=$(if ($_.FullyQualifiedErrorId -cmatch '^[A-Za-z0-9_.,:+-]{1,160}$') { $_.FullyQualifiedErrorId } else { 'UNCLASSIFIED' })
    }
    [Console]::Error.WriteLine("Native update cycle failed at $Stage.")
} finally {
    try {
        if ($null -ne $Relaunched -and -not $Relaunched.HasExited) {
            [void]$Relaunched.CloseMainWindow()
            if (-not $Relaunched.WaitForExit(30000)) { throw 'Owned updated application remains active.' }
        }
        if ($null -ne $PreparedCertificate) { Remove-FundsTraceUpdateCertificate $PreparedCertificate }
        if (Test-Path -LiteralPath $FixtureRoot) { Remove-Item -LiteralPath $FixtureRoot -Recurse -Force }
    } catch {
        $Failed=$true
        if ($null -ne $Report) {
            $Report.status='failed'
            $Report['privateFixtureCleanupFailed']=$true
            if (-not $Report.ContainsKey('failedCheck') -or -not $Report['failedCheck']) { $Report.failedCheck='privateFixtureCleanup' }
        }
    }
    if ($null -ne $Report) { $Report | ConvertTo-Json -Depth 12 | Set-Content -LiteralPath $ReportPath -Encoding utf8 }
}
if ($Failed) { exit 1 }
$Report | ConvertTo-Json -Depth 12 -Compress
exit 0
