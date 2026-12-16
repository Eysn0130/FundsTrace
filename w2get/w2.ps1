# W2 on the acceptance PC as it is (-Mode acceptance: no system or security setting is changed), one command. Fetched by its user from this public branch:
#   iwr -Headers @{Accept='application/vnd.github.raw'} 'https://api.github.com/repos/Eysn0130/FundsTrace/contents/w2get/w2.ps1?ref=claude/project-thread-3e703u' -OutFile C:\w2.ps1
#   powershell -ep bypass -File C:\w2.ps1
# The two download links below are short-lived Actions artifact links, filled in just before the run:
# the bundle (Python, hash-checked wheels, source, kit) and the candidate installer. Synthetic only.
param([string]$Step = 'all')
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-w2'
New-Item -ItemType Directory -Force $Root | Out-Null
$Log = Join-Path $Root 'w2.log.txt'
function L($m) { $line = "$((Get-Date).ToUniversalTime().ToString('HH:mm:ss'))Z $m"; Add-Content -LiteralPath $Log -Value $line; Write-Host $line }

function Get-Parallel([string]$Url, [string]$Target) {
    # The blob host serves one connection slowly; ranges in parallel, each retried.
    $head = & curl.exe -sS -r 0-0 -D - -o NUL $Url
    $size = [int64](($head | Select-String 'Content-Range: bytes 0-0/(\d+)').Matches[0].Groups[1].Value)
    $n = 24; $part = [math]::Ceiling($size / $n)
    $procs = 0..($n - 1) | ForEach-Object {
        $s = $_ * $part; $e = [math]::Min($size - 1, $s + $part - 1)
        Start-Process curl.exe -ArgumentList "-sS --retry 8 --retry-all-errors -r $s-$e -o `"$Target.p$_`" `"$Url`"" -PassThru -NoNewWindow
    }
    $procs | Wait-Process
    $out = [IO.File]::Create($Target)
    try { 0..($n - 1) | ForEach-Object { $b = [IO.File]::ReadAllBytes("$Target.p$_"); $out.Write($b, 0, $b.Length) } } finally { $out.Close() }
    0..($n - 1) | ForEach-Object { Remove-Item -LiteralPath "$Target.p$_" -Force }
    if ((Get-Item -LiteralPath $Target).Length -ne $size) { throw "Incomplete download of $Target" }
    L "downloaded $(Split-Path -Leaf $Target) bytes=$size"
}

$BundleUrl = '__BUNDLE_URL__'
$CandidateUrl = '__CANDIDATE_URL__'
# The published 0.1.17 installer: installed first, so the candidate goes on as an upgrade.
$PreviousUrl = '__PREVIOUS_URL__'
$PreviousSha = '__PREVIOUS_SHA__'
$CandidateSha = '__CANDIDATE_SHA__'
L "user=$env:USERNAME os=$((Get-CimInstance Win32_OperatingSystem).Caption) defender=$((Get-MpComputerStatus).RealTimeProtectionEnabled)"
if ($Step -in 'all', 'download') {
    Get-Parallel $BundleUrl (Join-Path $Root 'bundle.zip')
    Get-Parallel $CandidateUrl (Join-Path $Root 'candidate.zip')
}
# The upgrade step only on a PC without FundsTrace: never put 0.1.17 over a newer installation that holds data.
$PreviousArgs = @()
$Existing = Get-ItemProperty -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -ErrorAction SilentlyContinue
L "existing installation: $(if ($Existing) { $Existing.DisplayVersion } else { 'none' })"
if (-not $Existing -and $PreviousUrl -notlike '__*') {
    $Previous = Join-Path $Root 'previous.exe'
    & curl.exe -sS -L --retry 8 -o $Previous $PreviousUrl
    if ((Get-FileHash -LiteralPath $Previous -Algorithm SHA256).Hash -ne $PreviousSha) { throw 'The previous installer is not the published 0.1.17.' }
    $PreviousArgs = @('-PreviousInstaller', $Previous)
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
foreach ($Name in 'bundle', 'candidate') {
    $Dir = Join-Path $Root $Name
    if (Test-Path -LiteralPath $Dir) { Remove-Item -LiteralPath $Dir -Recurse -Force }
    [IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $Root "$Name.zip"), $Dir)
}
$Bundle = Join-Path $Root 'bundle'
$Setup = Get-ChildItem (Join-Path $Root 'candidate') -Recurse -Filter 'FundsTrace-*.exe' | Sort-Object Length -Descending | Select-Object -First 1
$Hash = (Get-FileHash -LiteralPath $Setup.FullName -Algorithm SHA256).Hash
L "installer $($Setup.Name) sha256=$Hash"
if ($CandidateSha -notlike '__*' -and $Hash -ne $CandidateSha) { throw 'The installer is not the candidate this run was prepared for.' }
[IO.Compression.ZipFile]::ExtractToDirectory((Join-Path $Bundle 'kit.zip'), (Join-Path $Root 'kit-run'))
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'kit-run\bootstrap_w2.ps1') -Bundle $Bundle -Installer $Setup.FullName -Work (Join-Path $Root 'work') -Mode acceptance @PreviousArgs -Uninstall -Clean
$Run = Get-ChildItem (Join-Path $Root 'work\out') -Directory | Sort-Object Name | Select-Object -Last 1
# What the operator reads off the screen; the evidence stays on this PC (C:\ft-w2\work).
$S = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName 'summary.json') -Encoding UTF8 | ConvertFrom-Json
L "RUN $($Run.Name)"
foreach ($Name in 'fw-asis') {
    $M = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName "$Name\matrix.json") -Encoding UTF8 | ConvertFrom-Json
    L "$Name matrix pass=$($M.verdict.pass) escaped=$(@($M.verdict.escaped).Count) inside_hits=$((($M.verdict.hits_from_inside | ConvertTo-Json -Compress)))"
}
$F = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName 'fw-asis\failure.json') -Encoding UTF8 | ConvertFrom-Json
L "failure pass=$($F.pass) cancel_s=$($F.cancel.cancel_to_return_seconds)"
L "contract_exit=$($S.contract_exit) firewall=$(($S.fw_asis.active | ConvertTo-Json -Compress))"
L "install=$((Get-Content -Raw (Join-Path $Run.FullName 'install.json')) -replace '\s+', '')"
L "prepare=$(($S.review_prepare | ConvertTo-Json -Compress))"
if (Test-Path -LiteralPath (Join-Path $Run.FullName 'uninstall.json')) { L "uninstall=$((Get-Content -Raw (Join-Path $Run.FullName 'uninstall.json')) -replace '\s+', '')" }
L "evidence sha256=$((Get-FileHash -LiteralPath (Join-Path $Run.FullName 'EVIDENCE.sha256') -Algorithm SHA256).Hash)"
# The acceptance PC stays usable: the candidate goes back on after the real uninstall (data was kept).
$Again = Start-Process -FilePath $Setup.FullName -ArgumentList '/S' -PassThru -Wait
L "reinstalled exit=$($Again.ExitCode) version=$((Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -ErrorAction SilentlyContinue).DisplayVersion)"
L 'DONE'
