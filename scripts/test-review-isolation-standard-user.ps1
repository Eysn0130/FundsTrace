#Requires -Version 7.0
# The Windows review container's contract, run as a disposable standard user.
#
# The review files and Node are staged by that user under its own profile, whose
# path holds Chinese characters, as an installation under a user's profile does.
# The container then grants itself read access to them as a standard user can.
# Disposable hosted runner only: it creates and removes a local account.
param(
    [Parameter(Mandatory = $true)][string]$Installation,
    [Parameter(Mandatory = $true)][string]$Node,
    [Parameter(Mandatory = $true)][string]$ReportDirectory
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $IsWindows -or $env:GITHUB_ACTIONS -cne 'true' -or -not $env:RUNNER_TEMP) {
    throw 'The standard-user review check runs on a disposable GitHub Actions Windows runner only.'
}
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Installation = [IO.Path]::GetFullPath($Installation)
$Node = [IO.Path]::GetFullPath($Node)
$ReportDirectory = [IO.Path]::GetFullPath($ReportDirectory)
[void](New-Item -ItemType Directory -Path $ReportDirectory -Force)
$RunId = [guid]::NewGuid().ToString('N')
$AccountName = 'FT复审' + $RunId.Substring(0, 10)
$Shared = Join-Path $env:RUNNER_TEMP ('review-shared-' + $RunId)
$User = $null; $Child = $null; $Failed = $false
try {
    $Password = [Security.SecureString]::new()
    foreach ($Character in ('Aa1!' + [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(36))).ToCharArray()) {
        $Password.AppendChar($Character)
    }
    $Password.MakeReadOnly()
    $User = New-LocalUser -Name $AccountName -Password $Password -AccountNeverExpires -Description 'Disposable FundsTrace review check account'
    Add-LocalGroupMember -SID ([Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')) -Member $User
    $Credential = [Management.Automation.PSCredential]::new(($env:COMPUTERNAME + '\' + $AccountName), $Password)
    # The user reads the staged installation and Node, and writes the report.
    [void](New-Item -ItemType Directory -Path $Shared)
    Copy-Item -LiteralPath $Node -Destination (Join-Path $Shared 'fundstrace-review-node.exe')
    foreach ($Path in @($Installation, $Shared, $ReportDirectory)) {
        $Rights = if ($Path -eq $ReportDirectory) { 'Modify' } else { 'ReadAndExecute' }
        $Acl = Get-Acl -LiteralPath $Path
        $Acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($User.SID, $Rights, 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
        Set-Acl -LiteralPath $Path -AclObject $Acl
    }
    $Python = (Get-Command python).Source
    $ChildScript = Join-Path $Shared 'review-check.ps1'
    $Template = @'
$ErrorActionPreference = 'Stop'
$Report = __REPORT__
trap { [Console]::Error.WriteLine('child: ' + $_.Exception.Message + ' at ' + $_.InvocationInfo.PositionMessage); exit 2 }
# Start-Process -Credential passes the caller's environment on, and the folder APIs then answer
# from it. Take this user's profile from the registry entry of its own SID.
$Sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$env:USERPROFILE = (Get-ItemProperty -LiteralPath "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList\$Sid").ProfileImagePath
$env:APPDATA = Join-Path $env:USERPROFILE 'AppData\Roaming'
$env:LOCALAPPDATA = Join-Path $env:USERPROFILE 'AppData\Local'
$env:TEMP = $env:TMP = Join-Path $env:LOCALAPPDATA 'Temp'
foreach ($Folder in @($env:APPDATA, $env:TEMP)) { [void](New-Item -ItemType Directory -Path $Folder -Force) }
$Principal = [Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())
$Facts = [ordered]@{ administrator = $Principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    profile = $env:LOCALAPPDATA; unicodeProfile = $env:LOCALAPPDATA -match '[^\x00-\x7F]' }
$Root = Join-Path $env:LOCALAPPDATA 'Programs\FundsTrace 复审\resources'
[void](New-Item -ItemType Directory -Path $Root -Force)
Copy-Item -LiteralPath (Join-Path __SHARED__ 'fundstrace-review-node.exe') -Destination (Join-Path $Root 'fundstrace-review-node.exe')
& __PYTHON__ -m app.services.official_review_runtime __INSTALLATION__ (Join-Path $Root 'review-runtime') win32-x64
$Facts.staged = $LASTEXITCODE -eq 0
$env:FUNDS_TRACE_REVIEW_FILES = Join-Path $Root 'review-runtime'
$env:FUNDS_TRACE_REVIEW_NODE = Join-Path $Root 'fundstrace-review-node.exe'
$Temp = Join-Path $env:LOCALAPPDATA 'Temp\review-tests'
& __PYTHON__ -m pytest tests/test_official_review_runtime.py tests/test_official_review_archive.py tests/test_review_workspace.py -q -p no:cacheprovider --basetemp $Temp -rA *> (Join-Path $Report 'pytest.txt')
$Facts.pytest = $LASTEXITCODE
$Facts | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Report 'standard-user.json') -Encoding utf8
exit $Facts.pytest
'@
    foreach ($Pair in @(@('__REPORT__', $ReportDirectory), @('__SHARED__', $Shared), @('__PYTHON__', $Python), @('__INSTALLATION__', $Installation))) {
        $Template = $Template.Replace($Pair[0], "'" + $Pair[1].Replace("'", "''") + "'")
    }
    [IO.File]::WriteAllText($ChildScript, $Template)
    $Out = Join-Path $ReportDirectory 'child.out.txt'; $Err = Join-Path $ReportDirectory 'child.err.txt'
    $Child = Start-Process -FilePath (Join-Path $PSHOME 'pwsh.exe') -ArgumentList @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $ChildScript + '"')) -Credential $Credential -LoadUserProfile -WorkingDirectory $ProjectRoot -RedirectStandardOutput $Out -RedirectStandardError $Err -PassThru
    if (-not $Child.WaitForExit(1200000)) { throw 'The standard-user review check timed out.' }
    foreach ($File in @($Out, $Err)) { if (Test-Path -LiteralPath $File) { Get-Content -LiteralPath $File | Select-Object -Last 40 } }
    if (Test-Path -LiteralPath (Join-Path $ReportDirectory 'pytest.txt')) { Get-Content -LiteralPath (Join-Path $ReportDirectory 'pytest.txt') | Select-Object -Last 40 }
    $Facts = Get-Content -Raw -LiteralPath (Join-Path $ReportDirectory 'standard-user.json') | ConvertFrom-Json
    $Facts | ConvertTo-Json
    if ($Facts.administrator -or -not $Facts.unicodeProfile -or -not $Facts.staged) { throw 'The check did not run as a standard user under a Unicode profile.' }
    if ($Child.ExitCode -ne 0) { throw 'The review contract failed as a standard user.' }
    $Summary = Get-Content -LiteralPath (Join-Path $ReportDirectory 'pytest.txt') | Select-String -Pattern '^PASSED .*test_windows_review_runs_in_a_container'
    if (-not $Summary) { throw 'The container review did not run as a standard user.' }
} catch {
    $Failed = $true
    [Console]::Error.WriteLine($_.Exception.Message)
} finally {
    if ($null -ne $Child -and -not $Child.HasExited) { $Child.Kill($true) }
    if ($null -ne $User) {
        Remove-LocalUser -SID $User.SID
        Get-CimInstance Win32_UserProfile | Where-Object { $_.SID -eq $User.SID.Value } | Remove-CimInstance
    }
}
if ($Failed) { exit 1 }
