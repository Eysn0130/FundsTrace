# Cloud PC check of the model line (synthetic, no case data): install time and first-start unpack with Defender on.
param([string]$Step = 'all')
$ErrorActionPreference = 'Stop'
$Root = 'C:\ftqa'; $Log = Join-Path $Root 'log.txt'
New-Item -ItemType Directory -Force $Root | Out-Null
function L($m) { $line = "$((Get-Date).ToUniversalTime().ToString('HH:mm:ss.fff'))Z $m"; Add-Content -LiteralPath $Log -Value $line; Write-Host $line }
$mp = Get-MpComputerStatus
L "defender realtime=$($mp.RealTimeProtectionEnabled) mode=$($mp.AMRunningMode) user=$env:USERNAME"
if ($Step -in 'all','install') {
  $u = 'https://productionresultssa13.blob.core.windows.net/actions-results/3d4be274-04ab-41f1-8be8-e95f9040fe5a/workflow-job-run-188fe01e-e899-50b1-9e22-713ec5b054a6/artifacts/923638e1924399eea6e1ce81494dc673b6c532c24dd92622eeaa721d11b9e5a4.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-candidate-48702290522.zip%22&rsct=application%2Fzip&se=2026-12-11T05%3A32%3A42Z&sig=vjfEhxtc94wYGTvBgCeNl3JH%2B2efg%2Ftb1Us0WNrcObE%3D&ske=2026-12-11T08%3A42%3A38Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-11T04%3A42%3A38Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-11T05%3A22%3A37Z&sv=2025-11-05'
  Get-Process curl -ErrorAction SilentlyContinue | Stop-Process -Force
  $head = & curl.exe -sS -r 0-0 -D - -o NUL $u
  $size = [int64](($head | Select-String 'Content-Range: bytes 0-0/(\d+)').Matches[0].Groups[1].Value)
  $n = 24; $part = [math]::Ceiling($size / $n)
  L "zip bytes=$size parts=$n"
  $t = Measure-Command {
    $procs = 0..($n-1) | ForEach-Object {
      $s = $_ * $part; $e = [math]::Min($size - 1, $s + $part - 1)
      Start-Process curl.exe -ArgumentList "-sS --retry 8 --retry-all-errors -r $s-$e -o $Root\p$_ `"$u`"" -PassThru -NoNewWindow
    }
    $procs | Wait-Process
    $out = [IO.File]::Create((Join-Path $Root 'cand.zip'))
    0..($n-1) | ForEach-Object { $b = [IO.File]::ReadAllBytes("$Root\p$_"); $out.Write($b, 0, $b.Length) }
    $out.Close()
  }
  L "download s=$([math]::Round($t.TotalSeconds,1)) bytes=$((Get-Item (Join-Path $Root 'cand.zip')).Length)"
  Remove-Item -Recurse -Force (Join-Path $Root 'cand') -ErrorAction SilentlyContinue
  Expand-Archive (Join-Path $Root 'cand.zip') (Join-Path $Root 'cand') -Force
  $exe = Get-ChildItem (Join-Path $Root 'cand') -Recurse -Filter '*.exe' | Sort-Object Length -Descending | Select-Object -First 1
  L "installer $($exe.Name) bytes=$($exe.Length)"
  $t = Measure-Command { $p = Start-Process -FilePath $exe.FullName -ArgumentList '/S' -PassThru -Wait }
  L "install s=$([math]::Round($t.TotalSeconds,1)) exit=$($p.ExitCode)"
}
$app = Get-ChildItem "$env:LOCALAPPDATA\Programs" -Recurse -Filter 'FundsTrace.exe' -Depth 2 -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $app) { $app = Get-ChildItem 'C:\Program Files' -Recurse -Filter 'FundsTrace.exe' -Depth 2 -ErrorAction SilentlyContinue | Select-Object -First 1 }
L "app $($app.FullName)"
if ($Step -in 'all','unpack') {
  $receipt = Get-Content -Raw (Join-Path $app.DirectoryName 'resources\runtime-archives.json') | ConvertFrom-Json
  $r = Join-Path $env:LOCALAPPDATA 'FundsTrace\r'; $ok = Join-Path $r "h-$($receipt.harness.id).ok"
  Get-Process FundsTrace -ErrorAction SilentlyContinue | Stop-Process -Force; Start-Sleep 2
  if (Test-Path $r) { cmd /d /c rd /s /q "\\?\$r" }
  L "receipt harness id=$($receipt.harness.id) entries=$($receipt.harness.entries) bytes=$($receipt.harness.bytes); cleared=$(-not (Test-Path $r))"
  $sw = [Diagnostics.Stopwatch]::StartNew()
  Start-Process -FilePath $app.FullName -ArgumentList '--agent' -WorkingDirectory $app.DirectoryName
  while (-not (Test-Path $ok) -and $sw.Elapsed.TotalSeconds -lt 900) { Start-Sleep -Milliseconds 500 }
  L "unpack ok=$(Test-Path $ok) s=$([math]::Round($sw.Elapsed.TotalSeconds,1))"
  $scan = Get-MpThreatDetection -ErrorAction SilentlyContinue | Measure-Object
  L "defender detections=$($scan.Count)"
}
