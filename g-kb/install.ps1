# Evidence only: fetch the #384 candidate (short-lived Actions link), check its digest, reinstall into a Chinese path.
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-cand\k388'; New-Item -ItemType Directory -Force $Root | Out-Null
$Url = 'https://productionresultssa1.blob.core.windows.net/actions-results/0566849d-f4c6-45b5-886e-9ff0a2cd8cdc/workflow-job-run-004fc25a-98db-5651-be31-ea46d3e76d84/artifacts/c97f99d5b3bda245c5d9a714d00251fb1d3caa2a468f71ecf66f5a2df1bc3b47.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-candidate-50128624811.zip%22&rsct=application%2Fzip&se=2026-12-17T21%3A11%3A51Z&sig=YbZk1PwAYNd2%2BCF3s8UdGfilXMhzRbqJzf%2BqGlU6glA%3D&ske=2026-12-18T00%3A57%3A48Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-17T20%3A57%3A48Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-17T21%3A01%3A46Z&sv=2025-11-05'
$Zip = Join-Path $Root 'cand.zip'
$head = & curl.exe -sS -r 0-0 -D - -o NUL $Url
$size = [int64](($head | Select-String 'Content-Range: bytes 0-0/(\d+)').Matches[0].Groups[1].Value)
$n = 16; $part = [math]::Ceiling($size / $n)
$procs = 0..($n - 1) | ForEach-Object {
    $s = $_ * $part; $e = [math]::Min($size - 1, $s + $part - 1)
    Start-Process curl.exe -ArgumentList "-sS --retry 8 --retry-all-errors -r $s-$e -o `"$Zip.p$_`" `"$Url`"" -PassThru -NoNewWindow
}
$procs | Wait-Process
$out = [IO.File]::Create($Zip)
try { 0..($n - 1) | ForEach-Object { $b = [IO.File]::ReadAllBytes("$Zip.p$_"); $out.Write($b, 0, $b.Length) } } finally { $out.Close() }
0..($n - 1) | ForEach-Object { Remove-Item -LiteralPath "$Zip.p$_" -Force }
if ((Get-Item $Zip).Length -ne $size) { throw 'incomplete' }
Expand-Archive -LiteralPath $Zip -DestinationPath (Join-Path $Root 'x') -Force
Remove-Item $Zip
$Exe = Get-ChildItem (Join-Path $Root 'x') -Recurse -Filter 'FundsTrace-*.exe' | Select-Object -First 1
$Want = ((Get-Content (Join-Path $Root 'x\windows-candidate.sha256') | Where-Object { $_ -like '*electron/FundsTrace-*-unsigned.exe' }) -split '\s+')[0]
$Got = (Get-FileHash $Exe.FullName).Hash.ToLower()
"installer $($Exe.Length) sha256=$Got expected=$Want match=$($Got -eq $Want)"
if ($Got -ne $Want) { throw 'digest mismatch' }
$Old = "$env:LOCALAPPDATA\Programs\FundsTrace\Uninstall FundsTrace.exe"
if (Test-Path -LiteralPath $Old) { $u = Start-Process $Old -ArgumentList '/S' -Wait -PassThru; "uninstalled old (data kept) exit=$($u.ExitCode)"; Start-Sleep 5 }
$Target = 'C:\软件 测试\FundsTrace'
$t = Get-Date
$i = Start-Process $Exe.FullName -ArgumentList "/S /D=$Target" -Wait -PassThru
"installed exit=$($i.ExitCode) seconds=$([math]::Round(((Get-Date)-$t).TotalSeconds,1)) exe=$(Test-Path (Join-Path $Target 'FundsTrace.exe'))"
(Get-Content -Raw (Join-Path $Target 'resources\backend\build-manifest.json') | ConvertFrom-Json).codeIdentity | Format-List
