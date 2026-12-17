# Evidence only: fetch the a0cbae07 knowledge candidate (short-lived Actions link), check its digest, reinstall into a Chinese path.
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-cand\ka0cb'; New-Item -ItemType Directory -Force $Root | Out-Null
$Url = 'https://productionresultssa15.blob.core.windows.net/actions-results/8bc8e8e4-3000-491f-8856-cdb6a6913eef/workflow-job-run-7d3a1e06-e9f4-5322-bd16-593180707d84/artifacts/742b8f7dea04cba887f561e163daa2d527e87680b7f6c3eabdf015bc248dfa42.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-candidate-50165621315.zip%22&rsct=application%2Fzip&se=2026-12-17T23%3A58%3A47Z&sig=fOK7nRth090jRRAwyERJuTasLH%2BOKO1W%2BQutiEVxRJ0%3D&ske=2026-12-18T02%3A04%3A03Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-17T22%3A04%3A03Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-17T23%3A48%3A42Z&sv=2025-11-05'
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
"winver build: " + (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' | ForEach-Object { "$($_.DisplayVersion) $($_.CurrentBuild).$($_.UBR)" })
Get-Process FundsTrace -ErrorAction SilentlyContinue | ForEach-Object { [void]$_.CloseMainWindow() }; Start-Sleep 5
$Old = Get-ChildItem "C:\*\FundsTrace\Uninstall FundsTrace.exe", "$env:LOCALAPPDATA\Programs\FundsTrace\Uninstall FundsTrace.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 | ForEach-Object FullName
"previous install: $Old"
if ($Old) { $u = Start-Process $Old -ArgumentList '/S' -Wait -PassThru; "uninstalled old (data kept) exit=$($u.ExitCode)"; Start-Sleep 5 }
$Target = 'C:\软件 测试\FundsTrace'
$t = Get-Date
$i = Start-Process $Exe.FullName -ArgumentList "/S /D=$Target" -Wait -PassThru
"installed exit=$($i.ExitCode) seconds=$([math]::Round(((Get-Date)-$t).TotalSeconds,1)) exe=$(Test-Path (Join-Path $Target 'FundsTrace.exe'))"
(Get-Content -Raw (Join-Path $Target 'resources\backend\build-manifest.json') | ConvertFrom-Json).codeIdentity | Format-List

$S = 'C:\kb-samples'
if (-not (Test-Path $S)) {
  iwr -Headers @{Accept='application/vnd.github.raw'} 'https://api.github.com/repos/Eysn0130/FundsTrace/contents/g-kb/kb-synthetic.zip?ref=claude/g-kb-accept' -OutFile C:\kb.zip
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  [IO.Compression.ZipFile]::ExtractToDirectory('C:\kb.zip', $S, [Text.Encoding]::UTF8); Remove-Item C:\kb.zip
}
"samples: " + (Get-ChildItem $S -Recurse -File).Count
"data folders: " + ((Get-ChildItem "$env:APPDATA\FundsTrace" -Directory -ErrorAction SilentlyContinue | ForEach-Object Name) -join ', ')
"RAM GB: " + [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1)
