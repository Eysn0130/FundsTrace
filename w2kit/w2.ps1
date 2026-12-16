# W2 on the acceptance PC, one command. Fetched by its user from this public branch:
#   iwr -Headers @{Accept='application/vnd.github.raw'} 'https://api.github.com/repos/Eysn0130/FundsTrace/contents/w2kit/w2.ps1?ref=claude/w2-kit-dryrun2' -OutFile C:\w2.ps1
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

$BundleUrl = 'https://productionresultssa32.blob.core.windows.net/actions-results/8fab4dab-e020-4ef8-ab46-1dec9653355a/workflow-job-run-7fcb5569-1c40-56c8-8921-0c6db1ad74ca/artifacts/cfa98518f3a1bffd6599603c797b5bff555809425e86d760f163c977effdf30e.zip?rscd=attachment%3B+filename%3D%22w2-bundle.zip%22&rsct=application%2Fzip&se=2026-12-11T06%3A44%3A38Z&sig=hNV6HncSBQn2zyMHxarkLwIV472iVZ9fTM%2Fz0J9jBJo%3D&ske=2026-12-11T08%3A33%3A07Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-11T04%3A33%3A07Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-11T06%3A34%3A33Z&sv=2025-11-05'
$CandidateUrl = 'https://productionresultssa11.blob.core.windows.net/actions-results/c07630e4-d683-4160-b549-4562fb977cc7/workflow-job-run-a2953928-60c8-5777-a0bc-f0d2b2a70b40/artifacts/c8a7389a6a5f977cca9f6acc5e4a1593c93db0fd40b199e86733028af97ca4d0.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-candidate-48721641107.zip%22&rsct=application%2Fzip&se=2026-12-11T06%3A44%3A41Z&sig=mTw340oRwlU7oLL8bDvexw1OuLwbxre9Ab6v1qkLBKU%3D&ske=2026-12-11T08%3A44%3A03Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-11T04%3A44%3A03Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-11T06%3A34%3A36Z&sv=2025-11-05'
$CandidateSha = 'DB4BE842D4BED7DA8ACE1ACF5DA71D0BBA08209A7A7370847808CF5398C57078'
L "user=$env:USERNAME os=$((Get-CimInstance Win32_OperatingSystem).Caption) defender=$((Get-MpComputerStatus).RealTimeProtectionEnabled)"
if ($Step -in 'all', 'download') {
    Get-Parallel $BundleUrl (Join-Path $Root 'bundle.zip')
    Get-Parallel $CandidateUrl (Join-Path $Root 'candidate.zip')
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
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root 'kit-run\bootstrap_w2.ps1') -Bundle $Bundle -Installer $Setup.FullName -Work (Join-Path $Root 'work') -Uninstall
$Run = Get-ChildItem (Join-Path $Root 'work\out') -Directory | Sort-Object Name | Select-Object -Last 1
# What the operator reads off the screen; the evidence stays on this PC (C:\ft-w2\work).
$S = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName 'summary.json') -Encoding UTF8 | ConvertFrom-Json
L "RUN $($Run.Name)"
foreach ($Name in 'fw-on', 'fw-off') {
    $M = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName "$Name\matrix.json") -Encoding UTF8 | ConvertFrom-Json
    L "$Name matrix pass=$($M.verdict.pass) escaped=$(@($M.verdict.escaped).Count) inside_hits=$((($M.verdict.hits_from_inside | ConvertTo-Json -Compress)))"
}
$C = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName 'fw-on\crash.json') -Encoding UTF8 | ConvertFrom-Json
L "crash control_reported=$($C.verdict.control_reported) dedicated_reported=$($C.verdict.dedicated_reported) local_dumps=$($C.local_dumps_key)"
$F = Get-Content -Raw -LiteralPath (Join-Path $Run.FullName 'fw-on\failure.json') -Encoding UTF8 | ConvertFrom-Json
L "failure pass=$($F.pass) cancel_s=$($F.cancel.cancel_to_return_seconds)"
L "contract_exit=$($S.contract_exit) loopback_exit=$($S.loopback_exit) pktmon_test_lines=$($S.pktmon_lines_test_address)"
L "prepare=$(($S.review_prepare | ConvertTo-Json -Compress))"
if (Test-Path -LiteralPath (Join-Path $Run.FullName 'uninstall.json')) { L "uninstall=$((Get-Content -Raw (Join-Path $Run.FullName 'uninstall.json')) -replace '\s+', '')" }
L "evidence sha256=$((Get-FileHash -LiteralPath (Join-Path $Run.FullName 'EVIDENCE.sha256') -Algorithm SHA256).Hash)"
L 'DONE'
