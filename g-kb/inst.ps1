# Evidence only: fetch a candidate artifact (short-lived Actions link), print its installer digest, reinstall at the default path (data kept).
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-cand\p399'; New-Item -ItemType Directory -Force $Root | Out-Null
$Url = 'https://productionresultssa10.blob.core.windows.net/actions-results/8583d25e-675c-4224-a4e2-a600adfd946f/workflow-job-run-d3e1f7ed-c357-5947-adfb-9fdaaa0e3f6f/artifacts/bf07ab6960a7cb71c34a28cd47877f9dee4e893e577fe9d750d9a6a4ca658efe.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-candidate-50185913216.zip%22__URL__rsct=application%2Fzip__URL__se=2026-12-18T01%3A10%3A56Z__URL__sig=OiHNzsGfRcD%2BoYVR4qA0kmUZ8tJwGCPzZs%2BwjPP9TlA%3D__URL__ske=2026-12-18T03%3A58%3A05Z__URL__skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb__URL__sks=b__URL__skt=2026-12-17T23%3A58%3A05Z__URL__sktid=398a6654-997b-47e9-b12b-9515b896b4de__URL__skv=2025-11-05__URL__sp=r__URL__spr=https__URL__sr=b__URL__st=2026-12-18T01%3A00%3A51Z__URL__sv=2025-11-05'
$Zip = Join-Path $Root 'cand.zip'
$head = & curl.exe -sS -r 0-0 -D - -o NUL $Url
$size = [int64](($head | Select-String 'Content-Range: bytes 0-0/(\d+)').Matches[0].Groups[1].Value)
$n = 16; $part = [math]::Ceiling($size / $n)
$procs = 0..($n - 1) | ForEach-Object { $s = $_ * $part; $e = [math]::Min($size - 1, $s + $part - 1); Start-Process curl.exe -ArgumentList "-sS --retry 8 --retry-all-errors -r $s-$e -o `"$Zip.p$_`" `"$Url`"" -PassThru -NoNewWindow }
$procs | Wait-Process
$out = [IO.File]::Create($Zip)
try { 0..($n - 1) | ForEach-Object { $b = [IO.File]::ReadAllBytes("$Zip.p$_"); $out.Write($b, 0, $b.Length) } } finally { $out.Close() }
0..($n - 1) | ForEach-Object { Remove-Item -LiteralPath "$Zip.p$_" -Force }
if ((Get-Item $Zip).Length -ne $size) { throw 'incomplete' }
Expand-Archive -LiteralPath $Zip -DestinationPath (Join-Path $Root 'x') -Force; Remove-Item $Zip
$Exe = Get-ChildItem (Join-Path $Root 'x') -Recurse -Filter 'FundsTrace-*.exe' | Select-Object -First 1
"installer $($Exe.Length) sha256=$((Get-FileHash $Exe.FullName).Hash)"
Get-Process FundsTrace -ErrorAction SilentlyContinue | ForEach-Object { [void]$_.CloseMainWindow() }; Start-Sleep 8
if (Get-Process FundsTrace,funds-trace-backend -ErrorAction SilentlyContinue) { throw 'close FundsTrace first' }
$Un = Get-ChildItem 'C:\*\FundsTrace\Uninstall FundsTrace.exe', "$env:LOCALAPPDATA\Programs\FundsTrace\Uninstall FundsTrace.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Un) { $u = Start-Process $Un.FullName -ArgumentList '/S' -Wait -PassThru; "uninstalled previous (data kept) exit=$($u.ExitCode)"; Start-Sleep 5 }
$i = Start-Process $Exe.FullName -ArgumentList '/S' -Wait -PassThru; "installed exit=$($i.ExitCode)"
$m = "$env:LOCALAPPDATA\Programs\FundsTrace\resources\backend\build-manifest.json"
(Get-Content -Raw $m | ConvertFrom-Json).codeIdentity | Format-List
