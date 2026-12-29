#Requires -Version 7.0
param(
    [Parameter(Mandatory = $true)][string]$InstallerPath,
    [Parameter(Mandatory = $true)][string]$ReportDirectory,
    [string]$PriorVersion = '',
    [string]$NextInstaller = '',
    [string]$NextUnpacked = '',
    [string]$TrustedCertificateFixture = '',
    [switch]$PublishedInAppUpdate,
    [switch]$PrivateInAppUpdate,
    [switch]$FreshInstallOnly
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
# Disposable hosted runner only: never create users or firewall rules on a workstation.
if (-not $IsWindows -or $env:GITHUB_ACTIONS -cne 'true' -or -not $env:RUNNER_TEMP -or
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString() -ne 'X64') {
    throw 'Standard-user compatibility requires native Windows x64 GitHub Actions.'
}
if ($FreshInstallOnly -and ($PublishedInAppUpdate -or $NextInstaller -or $NextUnpacked -or $TrustedCertificateFixture)) {
    throw 'Fresh installation cannot be combined with an update journey.'
}
if ($PrivateInAppUpdate -and ($FreshInstallOnly -or $PublishedInAppUpdate)) { throw 'Choose one update journey.' }
$Principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Runner administration is required for disposable test setup.' }
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$InstallerPath = [IO.Path]::GetFullPath($InstallerPath)
$ReportDirectory = [IO.Path]::GetFullPath($ReportDirectory)
if (-not (Test-Path -LiteralPath $InstallerPath -PathType Leaf) -or (Test-Path -LiteralPath $ReportDirectory)) {
    throw 'Require an existing installer and a new report directory.'
}
if ($env:GITHUB_RUN_ID -cnotmatch '\A[1-9][0-9]*\z' -or $env:GITHUB_RUN_ATTEMPT -cnotmatch '\A[1-9][0-9]*\z' -or
    $env:GITHUB_SHA -cnotmatch '\A[0-9a-f]{40}\z') { throw 'Missing standard-user run identity.' }
$Role = if ($FreshInstallOnly) { 'fresh-standard-user' } elseif ($PrivateInAppUpdate) { 'update-user' } else { 'standard-user' }
$Binding = [ordered]@{
    testRun = $env:GITHUB_RUN_ID; testAttempt = $env:GITHUB_RUN_ATTEMPT; testCommit = $env:GITHUB_SHA
    accountRole = $Role; targetSha256 = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash.ToLowerInvariant()
}
$RunId = [guid]::NewGuid().ToString('N')
$AccountName = 'FT兼容' + $RunId.Substring(0, 10)
$StageRoot = Join-Path $env:RUNNER_TEMP ('FundsTrace 普通用户 ' + $RunId)
$LifecycleRoot = Join-Path $StageRoot '安装 生命周期'
$InstallRoot = Join-Path $LifecycleRoot '应用 安装路径'
$Report = [ordered]@{ schemaVersion = 1; status = 'running'; failedCheck = $null; lifecycle = $Binding; checks = [ordered]@{};
    limits = @{ platform = 'Windows Server 2022'; windows10And11Interactive = $false;
        networkIsolation = 'installed Electron and backend outbound firewall block; loopback retained'; systemDpi = $false } }
if ($FreshInstallOnly) { $Report.mode = 'fresh' }
if ($PublishedInAppUpdate) {
    # The real updater needs HTTPS. Keep the backend offline; do not claim the
    # separate offline-Electron check from this explicitly online journey.
    $Report.limits.networkIsolation = 'installed backend outbound block; Electron online for official update feed'
}
$Stage = 'setup'; $User = $null; $Child = $null; $Failed = $false
$RuleNames = @(); $Profiles = @(); $RootOwned = $false
function Quote-Literal([string]$Value) { "'" + $Value.Replace("'", "''") + "'" }
try {
    [void](New-Item -ItemType Directory -Path $ReportDirectory)
    [void](New-Item -ItemType Directory -Path $StageRoot); $RootOwned = $true
    $Stage = 'standardAccount'
    $Password = [Security.SecureString]::new()
    foreach ($Character in ('Aa1!' + [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36))).ToCharArray()) {
        $Password.AppendChar($Character)
    }
    $Password.MakeReadOnly()
    $User = New-LocalUser -Name $AccountName -Password $Password -AccountNeverExpires -Description 'Disposable FundsTrace CI compatibility account'
    Add-LocalGroupMember -SID ([Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')) -Member $User
    $Credential = [Management.Automation.PSCredential]::new(($env:COMPUTERNAME + '\' + $AccountName), $Password)
    foreach ($Directory in @($StageRoot, $ReportDirectory)) {
        $Acl = Get-Acl -LiteralPath $Directory
        $Acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($User.SID, 'Modify', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
        Set-Acl -LiteralPath $Directory -AclObject $Acl
    }
    $Report.checks.standardAccount = $true
    $Stage = 'offlineRules'
    $Profiles = @(Get-NetFirewallProfile | Select-Object Name, Enabled)
    foreach ($Profile in $Profiles) { Set-NetFirewallProfile -Name $Profile.Name -Enabled True }
    $ActiveProfiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
    if ($ActiveProfiles.Count -ne 3 -or @($ActiveProfiles | Where-Object { [string]$_.Enabled -cne 'True' }).Count -gt 0) {
        throw 'All effective firewall profiles must be enabled for isolation.'
    }
    $Report.checks.firewallProfilesEnabled = $true
    $BlockedPrograms = @((Join-Path $InstallRoot 'resources/backend/funds-trace-backend.exe'))
    if (-not $PublishedInAppUpdate) { $BlockedPrograms += (Join-Path $InstallRoot 'FundsTrace.exe') }
    foreach ($Program in $BlockedPrograms) {
        $Name = 'FundsTrace-CI-' + $RunId + '-' + $RuleNames.Count
        [void](New-NetFirewallRule -Name $Name -DisplayName $Name -Direction Outbound -Action Block -Program $Program -Profile Any)
        $RuleNames += $Name
        $Rule = Get-NetFirewallRule -Name $Name -PolicyStore ActiveStore
        if ($Rule.Enabled -ne 'True' -or $Rule.Action -ne 'Block' -or $Rule.Direction -ne 'Outbound') { throw 'Network isolation was not active.' }
    }
    $Report.checks.offlineRules = $true
    $Stage = 'standardUserLifecycle'
    $ChildScript = Join-Path $StageRoot 'run.ps1'
    $Template = @'
$ErrorActionPreference = 'Stop'
try {
    $Identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $Principal = [Security.Principal.WindowsPrincipal]::new($Identity)
    if ($Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Expected standard token.' }
    $env:USERPROFILE = [Environment]::GetFolderPath('UserProfile')
    $env:APPDATA = [Environment]::GetFolderPath('ApplicationData')
    # CreateProcessWithLogonW inherits the invoking runner's environment. This
    # fresh disposable profile uses the normal local AppData location explicitly.
    $env:LOCALAPPDATA = Join-Path $env:USERPROFILE 'AppData\Local'
    if (-not $env:USERPROFILE.Contains('FT兼容') -or -not $env:APPDATA.StartsWith($env:USERPROFILE, [StringComparison]::OrdinalIgnoreCase)) { throw 'Expected own Unicode profile.' }
    $env:TEMP = __STAGE__; $env:TMP = $env:TEMP
    $env:CI = 'true'; $env:GITHUB_ACTIONS = 'true'
    # The disposable user's process need not inherit the runner's GitHub variables.
    $Binding = __REPORT_BINDING__ | ConvertFrom-Json
    $RunArguments = @{ TestRun = $Binding.testRun; TestAttempt = $Binding.testAttempt; TestCommit = $Binding.testCommit }
    [void](New-Item -ItemType Directory -Path $env:LOCALAPPDATA -Force)
    $CacheProbe = Join-Path $env:LOCALAPPDATA ('FundsTrace CI cache probe ' + [guid]::NewGuid().ToString('N'))
    try {
        [void](New-Item -ItemType Directory -Path $CacheProbe)
        [IO.File]::WriteAllText((Join-Path $CacheProbe 'synthetic.txt'), 'SYN cache write probe')
    } finally { if (Test-Path -LiteralPath $CacheProbe) { Remove-Item -LiteralPath $CacheProbe -Recurse -Force } }
    @{ lifecycle = $Binding; standardToken = $true; unicodeProfile = $true; ownAppData = $true; ownLocalAppData = $true;
        localCacheBaseWritable = $true } | ConvertTo-Json | Set-Content -LiteralPath __ENV_REPORT__ -Encoding utf8
    $Result = 1
    try {
        & __LIFECYCLE__ @RunArguments -InstallerPath __INSTALLER__ -ReportPath __REPORT__ -CiTemporaryRoot __LIFECYCLE_ROOT__ -PriorVersion __PRIOR_VERSION__ -NextInstaller __NEXT_INSTALLER__ -NextUnpacked __NEXT_UNPACKED__ -TrustedCertificateFixture __CERTIFICATE_FIXTURE__ -PublishedInAppUpdate:__PUBLISHED_UPDATE__ -PrivateInAppUpdate:__PRIVATE_UPDATE__ -FreshInstallOnly:__FRESH_INSTALL__
        $Result = $LASTEXITCODE
    } finally {
        # Installer-private temp files belong to this token. Clean them before
        # the parent removes this account, without widening their ACLs.
        Remove-Item -LiteralPath $env:TEMP -Recurse -Force
        @{ lifecycle = $Binding; standardToken = $true; unicodeProfile = $true; ownAppData = $true; ownLocalAppData = $true;
            localCacheBaseWritable = $true; ownTemporaryRemoved = $true } | ConvertTo-Json | Set-Content -LiteralPath __ENV_REPORT__ -Encoding utf8
    }
    exit $Result
} catch { [Console]::Error.WriteLine('Standard-user compatibility child failed.'); exit 1 }
'@
    $Template = $Template.Replace('__PUBLISHED_UPDATE__', $(if ($PublishedInAppUpdate) { '$true' } else { '$false' }))
    $Template = $Template.Replace('__PRIVATE_UPDATE__', $(if ($PrivateInAppUpdate) { '$true' } else { '$false' }))
    $Template = $Template.Replace('__FRESH_INSTALL__', $(if ($FreshInstallOnly) { '$true' } else { '$false' }))
    $Replacements = @{
        '__REPORT_BINDING__' = ($Binding | ConvertTo-Json -Compress)
        '__STAGE__' = $StageRoot; '__ENV_REPORT__' = (Join-Path $ReportDirectory 'standard-user-environment.json')
        '__LIFECYCLE__' = (Join-Path $PSScriptRoot 'test-windows-installer.ps1'); '__INSTALLER__' = $InstallerPath
        '__REPORT__' = (Join-Path $ReportDirectory 'native-installer-smoke.json'); '__LIFECYCLE_ROOT__' = $LifecycleRoot
        '__PRIOR_VERSION__' = $PriorVersion
        '__NEXT_INSTALLER__' = $NextInstaller; '__NEXT_UNPACKED__' = $NextUnpacked
        '__CERTIFICATE_FIXTURE__' = $TrustedCertificateFixture
    }
    foreach ($Key in $Replacements.Keys) { $Template = $Template.Replace($Key, (Quote-Literal $Replacements[$Key])) }
    $Tokens = $null; $ParseErrors = $null
    [void][Management.Automation.Language.Parser]::ParseInput($Template, [ref]$Tokens, [ref]$ParseErrors)
    if ($ParseErrors.Count -gt 0) { throw 'Standard-user test script could not be parsed.' }
    [IO.File]::WriteAllText($ChildScript, $Template)
    $Child = Start-Process -FilePath (Join-Path $PSHOME 'pwsh.exe') -ArgumentList @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $ChildScript + '"')) -Credential $Credential -LoadUserProfile -WorkingDirectory $ProjectRoot -PassThru
    # Two silent replacements and the update journeys come on top of the ordinary lifecycle.
    if (-not $Child.WaitForExit($(if ($PrivateInAppUpdate) { 3300000 } else { 1800000 }))) { throw 'Standard-user lifecycle timed out.' }
    if ($Child.ExitCode -ne 0) { throw 'Standard-user lifecycle failed.' }
    $Environment = Get-Content -Raw -LiteralPath (Join-Path $ReportDirectory 'standard-user-environment.json') | ConvertFrom-Json
    foreach ($Name in @('standardToken', 'unicodeProfile', 'ownAppData', 'ownLocalAppData', 'localCacheBaseWritable', 'ownTemporaryRemoved')) { if ($Environment.$Name -ne $true) { throw 'Standard-user environment check failed.' } }
    $Lifecycle = Get-Content -Raw -LiteralPath (Join-Path $ReportDirectory 'native-installer-smoke.json') | ConvertFrom-Json
    if ($Lifecycle.status -cne 'passed') { throw 'Standard-user installation checks failed.' }
    foreach ($Name in $Binding.Keys) {
        if ($Environment.lifecycle.$Name -cne $Binding[$Name] -or $Lifecycle.lifecycle.$Name -cne $Binding[$Name]) {
            throw 'Standard-user lifecycle run or candidate differs.'
        }
    }
    if ($FreshInstallOnly) {
        $Version = (Get-Content -Raw -LiteralPath (Join-Path $ProjectRoot 'desktop/package.json') | ConvertFrom-Json).version
        $InstallerSha256 = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash.ToLowerInvariant()
        $InstallerBytes = (Get-Item -LiteralPath $InstallerPath).Length
        if ($Lifecycle.mode -cne 'fresh' -or $Lifecycle.fixtureOrigin -cne 'current-seeded' -or
            $Lifecycle.targetVersion -cne $Version -or $Lifecycle.currentVersion -cne $Version -or
            $Lifecycle.currentInstallerSha256 -cne $InstallerSha256 -or $Lifecycle.currentInstallerBytes -ne $InstallerBytes -or
            $Lifecycle.checks.cleanup -cne 'passed') { throw 'Fresh lifecycle identity or cleanup is inconsistent.' }
        foreach ($Check in $Lifecycle.checks.PSObject.Properties) {
            if ($Check.Value -cne 'passed') { throw 'Fresh lifecycle has an incomplete check.' }
        }
        $Report.targetVersion = $Version; $Report.currentInstallerSha256 = $InstallerSha256
        $Report.currentInstallerBytes = $InstallerBytes
    }
    $Report.checks.standardUserLifecycle = $true
} catch {
    $Failed = $true; $Report.failedCheck = $Stage
    [Console]::Error.WriteLine("Standard-user compatibility failed at $Stage.")
} finally {
    try {
        $Stage = 'removeFirewallRules'
        foreach ($Name in $RuleNames) { Remove-NetFirewallRule -Name $Name }
        $Report.checks.firewallRulesRemoved = $true
        $Stage = 'restoreFirewallProfiles'
        foreach ($Profile in $Profiles) { Set-NetFirewallProfile -Name $Profile.Name -Enabled $Profile.Enabled }
        $Report.checks.firewallProfilesRestored = $true
        $Stage = 'releaseTestProcess'
        if ($null -ne $Child -and -not $Child.HasExited) { throw 'Owned test process remains active; do not delete its profile.' }
        if ($null -ne $Child) { $Child.Dispose(); $Child = $null }
        $Report.checks.testProcessClosed = $true
        if ($null -ne $User) {
            $Stage = 'unloadTestProfile'
            $Deadline = [DateTime]::UtcNow.AddSeconds(60)
            do {
                $Profile = Get-CimInstance Win32_UserProfile -Filter ("SID='" + $User.SID.Value + "'")
                if ($null -eq $Profile -or -not $Profile.Loaded) { break }
                # Profile service cleanup can finish after the final process exits.
                # Wait for that owned SID; never force-unload a hive or kill by name.
                Start-Sleep -Milliseconds 500
            } while ([DateTime]::UtcNow -lt $Deadline)
            if ($null -ne $Profile) {
                if ($Profile.Loaded) { throw 'Owned test profile remains loaded.' }
                $Profile | Remove-CimInstance
            }
            $Report.checks.testProfileRemoved = $true
            $Stage = 'removeTestAccount'
            Remove-LocalUser -SID $User.SID
            $Report.checks.testAccountRemoved = $true
        }
        $Stage = 'removeTestTemporary'
        if ($RootOwned -and (Test-Path -LiteralPath $StageRoot)) { Remove-Item -LiteralPath $StageRoot -Recurse -Force }
        $Report.checks.testTemporaryRemoved = $true
        $Report.checks.cleanup = $true
    } catch {
        $Failed = $true; if (-not $Report.failedCheck) { $Report.failedCheck = $Stage }
        $Report.cleanupFailureType = $_.Exception.GetType().FullName
    }
    if ($null -ne $Child) { $Child.Dispose() }
    $Report.status = $(if ($Failed) { 'failed' } else { 'passed' })
    $Report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $ReportDirectory 'compatibility.json') -Encoding utf8
}
if ($Failed) { exit 1 }
$Journey = if ($FreshInstallOnly) {
    'fresh EXE, first normal empty GUI and current-seeded compatibility'
} elseif ($PublishedInAppUpdate) {
    'official in-app update'
} elseif ($PrivateInAppUpdate) {
    'in-app update from the prior release, in-app update to the next one'
} elseif ($NextInstaller) {
    'upgrade and private update fixture'
} else { 'overwrite upgrade' }
Write-Host "Standard-user $Journey and uninstall retention passed on Windows Server ($($Report.limits.networkIsolation))."
