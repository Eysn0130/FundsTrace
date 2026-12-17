# W2 formal evidence on the acceptance PC: set up from the uploaded bundle, install the candidate, run the kit.
# Windows PowerShell 5.1, in the terminal user's interactive session (administrator, UAC off). Offline-capable:
# Python and every wheel come from the bundle and are checked by the lock file's hashes.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File bootstrap_w2.ps1 -Bundle "$env:USERPROFILE\Downloads\ft-w2-bundle" -Installer <setup.exe>
param(
    [Parameter(Mandatory = $true)][string]$Bundle,
    [Parameter(Mandatory = $true)][string]$Installer,
    [string]$Work = 'C:\ft-w2',
    [ValidateSet('runner', 'acceptance')][string]$Mode = 'acceptance',
    # Installed first, so the candidate goes on as an upgrade (item 10, upgrade then real uninstall).
    [string]$PreviousInstaller = '',
    [switch]$SkipInstall,
    [switch]$Uninstall,
    [switch]$FailFast,
    [switch]$DefenderPass,
    [switch]$Clean
)
# Runner mode switches firewall, audit, WER, LocalDumps and Defender settings: only on a disposable
# GitHub-hosted machine, never on an acceptance PC (the maintainer's rule: its security settings stay as they are).
if ($Mode -eq 'runner' -and -not ($env:GITHUB_ACTIONS -eq 'true' -and $env:RUNNER_ENVIRONMENT -eq 'github-hosted')) {
    throw 'Runner mode changes system settings and runs only on a GitHub-hosted runner; use -Mode acceptance.'
}
$ErrorActionPreference = 'Stop'
$Log = New-Item -ItemType Directory -Path $Work -Force
Start-Transcript -LiteralPath (Join-Path $Work 'bootstrap.transcript.txt') -Append | Out-Null
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    function Expand-Fresh([string]$Zip, [string]$Target) {
        if (Test-Path -LiteralPath $Target) { Remove-Item -LiteralPath $Target -Recurse -Force }
        [IO.Compression.ZipFile]::ExtractToDirectory($Zip, $Target)
    }
    # Python 3.11.9 from the official nuget package (its SHA-512 was checked against the nuget catalog when bundled).
    $Py = Join-Path $Work 'py'
    if (-not (Test-Path -LiteralPath (Join-Path $Py 'tools\python.exe'))) { Expand-Fresh (Join-Path $Bundle 'python.3.11.9.nupkg') $Py }
    $Python = Join-Path $Py 'tools\python.exe'
    & $Python -c "import sys; print(sys.version)"
    Expand-Fresh (Join-Path $Bundle 'repo.zip') (Join-Path $Work 'repo')
    Expand-Fresh (Join-Path $Bundle 'kit.zip') (Join-Path $Work 'kit')
    $Repo = Join-Path $Work 'repo'; $Kit = Join-Path $Work 'kit'
    $Wheels = Join-Path $Bundle 'wheels'
    if (-not (Test-Path -LiteralPath $Wheels)) {
        $Wheels = Join-Path $Work 'wheels'
        if (-not (Test-Path -LiteralPath $Wheels)) { [IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $Bundle 'wheels.zip'), $Work) }
    }
    & $Python -m ensurepip --default-pip 2>&1 | Select-Object -Last 1
    & $Python -m pip install --disable-pip-version-check --no-index --find-links $Wheels --require-hashes -r (Join-Path $Repo 'requirements-dev.lock')
    if ($LASTEXITCODE -ne 0) { throw 'The bundled wheels did not install.' }

    $Upgrade = [ordered]@{}
    if ($PreviousInstaller) {
        $Previous = Start-Process -FilePath $PreviousInstaller -ArgumentList '/S' -PassThru -Wait
        if ($Previous.ExitCode -ne 0) { throw "The previous installer ended with $($Previous.ExitCode)." }
        $Upgrade.previous_sha256 = (Get-FileHash -LiteralPath $PreviousInstaller -Algorithm SHA256).Hash
        $Upgrade.previous_version = (Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -ErrorAction SilentlyContinue).DisplayVersion
    }
    if (-not $SkipInstall) {
        $Installed = Start-Process -FilePath $Installer -ArgumentList '/S' -PassThru -Wait
        if ($Installed.ExitCode -ne 0) { throw "The candidate installer ended with $($Installed.ExitCode)." }
    }
    # The per-user installation records its folder under the installer's own key (as scripts/test-windows-installer.ps1 reads it).
    $Location = (Get-ItemProperty -LiteralPath 'HKCU:\Software\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -Name InstallLocation -ErrorAction SilentlyContinue).InstallLocation
    if (-not $Location) { $Location = Join-Path $env:LOCALAPPDATA 'Programs\FundsTrace' }
    if (-not (Test-Path -LiteralPath (Join-Path $Location 'FundsTrace.exe'))) { throw 'No FundsTrace installation was found for this user.' }
    $Entry = [pscustomobject]@{ InstallLocation = $Location }
    $Resources = Join-Path $Location 'resources'
    if (-not (Test-Path -LiteralPath (Join-Path $Resources 'review-runtime.tar'))) { throw 'The installation carries no review archive.' }

    $Out = Join-Path $Work 'out'
    $Extra = @()
    if ($FailFast) { $Extra += '-FailFast' }
    if ($DefenderPass) { $Extra += '-DefenderPass' }
    $Upgrade.installed_version = (Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -ErrorAction SilentlyContinue).DisplayVersion
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Kit 'run_w2.ps1') -Mode $Mode -Repo $Repo -Resources $Resources -Python $Python -Out $Out -Installer $Installer -StageAsNormalUser @Extra
    $Run = Get-ChildItem -LiteralPath $Out -Directory | Sort-Object Name | Select-Object -Last 1
    $Upgrade | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Run.FullName 'install.json') -Encoding UTF8
    # Item 7, read here: the audit log, the DNS client log and pktmon by time window (captured on the runner only).
    if ($Mode -eq 'runner') { & $Python (Join-Path $Kit 'read_w2.py') $Run.FullName }
    # What exactly ran: the source subset and every kit file.
    $Identity = [ordered]@{ repo_zip_sha256 = (Get-FileHash -LiteralPath (Join-Path $Bundle 'repo.zip')).Hash
        kit = @(Get-ChildItem -LiteralPath $Kit -File | ForEach-Object { [ordered]@{ name = $_.Name; sha256 = (Get-FileHash -LiteralPath $_.FullName).Hash } }) }
    $Identity | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $Run.FullName 'identity.json') -Encoding UTF8

    if ($Uninstall) {
        # Item 10 on this PC: the real uninstall removes the container profile and the crash-report exclusion.
        $Sid = & $Python -c "import sys; sys.path.insert(0, sys.argv[1]); from app.services import review_isolation_win as w; print(w.container_sid(create=False)[1])" $Repo
        $Mappings = 'HKCU:\Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings'
        $Before = [ordered]@{ container = (Test-Path -LiteralPath (Join-Path $Mappings $Sid)); exclusion = $null -ne (Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications' -Name 'fundstrace-review-node.exe' -ErrorAction SilentlyContinue) }
        $Uninstaller = Join-Path $Entry.InstallLocation 'Uninstall FundsTrace.exe'
        $Done = Start-Process -FilePath $Uninstaller -ArgumentList '/S' -PassThru -Wait
        Start-Sleep -Seconds 20
        $After = [ordered]@{ container = (Test-Path -LiteralPath (Join-Path $Mappings $Sid)); exclusion = $null -ne (Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\Windows Error Reporting\ExcludedApplications' -Name 'fundstrace-review-node.exe' -ErrorAction SilentlyContinue); unpacked = (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'FundsTrace\r')) }
        [ordered]@{ exit = $Done.ExitCode; before = $Before; after = $After } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Run.FullName 'uninstall.json') -Encoding UTF8
    }
    if ($Clean) {
        # Leave the PC as before the run: the container profile, both exclusions, unpacked and staged trees.
        & $Python -c "import ctypes, sys; sys.path.insert(0, sys.argv[1]); from app.services import review_isolation_win as w; w.delete_container(); ctypes.WinDLL('wer').WerRemoveExcludedApplication(w.NODE_NAME, 0)" $Repo
        foreach ($Path in @((Join-Path $env:LOCALAPPDATA 'FundsTrace\r'), (Join-Path $env:LOCALAPPDATA 'Programs\FundsTrace 复审'))) {
            if (Test-Path -LiteralPath $Path) { cmd /d /c rd /s /q ("\\?\" + $Path) }
        }
        $Left = [ordered]@{ unpacked = (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'FundsTrace\r'));
            staged = (Test-Path -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\FundsTrace 复审')) }
        $Left | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Run.FullName 'cleanup.json') -Encoding UTF8
    }
    # Every file of the run, the late ones included.
    Get-ChildItem -LiteralPath $Run.FullName -Recurse -File | Where-Object Name -ne 'EVIDENCE-ALL.sha256' | Sort-Object FullName | ForEach-Object {
        (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash + "`t" + $_.FullName.Substring($Run.FullName.Length + 1)
    } | Set-Content -LiteralPath (Join-Path $Run.FullName 'EVIDENCE-ALL.sha256') -Encoding UTF8
    $Zip = Join-Path $Work ('w2-evidence-' + $Run.Name + '.zip')
    if (Test-Path -LiteralPath $Zip) { Remove-Item -LiteralPath $Zip -Force }
    [IO.Compression.ZipFile]::CreateFromDirectory($Run.FullName, $Zip)
    Write-Host ('EVIDENCE ' + $Zip)
} finally {
    Stop-Transcript | Out-Null
}
