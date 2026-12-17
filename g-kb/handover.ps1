# Evidence only: hand 8C16G back to P line - restore its data folder, install the #342 candidate at the default path.
$ErrorActionPreference = 'Stop'
Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | Where-Object { $_.CommandLine -match 'kblog\.ps1' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force; 'logger stopped' }
Get-Process FundsTrace -ErrorAction SilentlyContinue | ForEach-Object { [void]$_.CloseMainWindow() }
Start-Sleep 10
if (Get-Process FundsTrace,funds-trace-backend,fundstrace-kb,funds-trace-llama-server -ErrorAction SilentlyContinue) { throw 'FundsTrace still running' }
$App = Join-Path $env:APPDATA 'FundsTrace'
Rename-Item (Join-Path $App 'data-v2') 'data-v2-g-kb-synthetic'
Rename-Item (Join-Path $App 'data-v2-pline-saved') 'data-v2'
'data folders: ' + ((Get-ChildItem $App -Directory | Where-Object Name -like 'data*' | ForEach-Object Name) -join ', ')
$Root = 'C:\ft-cand\k342'; New-Item -ItemType Directory -Force $Root | Out-Null
$Url = 'https://productionresultssa11.blob.core.windows.net/actions-results/7dc45abb-4d06-44f8-b4a9-591967a6ae84/workflow-job-run-f16d3a44-d37a-5c90-b344-943495c47926/artifacts/927fcb0b9c4548b7056cc586f5bab48afc060a036d0a3c90609f65f945ccd440.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-installer-only-50153324368.zip%22&rsct=application%2Fzip&se=2026-12-17T22%3A02%3A40Z&sig=3mNT0Aq3PqYqQcjft6DnOY2QPUetEekNKg4HOrca%2Fco%3D&ske=2026-12-17T23%3A55%3A00Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-17T19%3A55%3A00Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-17T21%3A52%3A35Z&sv=2025-11-05'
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
$Un = Get-ChildItem 'C:\*\FundsTrace\Uninstall FundsTrace.exe', "$env:LOCALAPPDATA\Programs\FundsTrace\Uninstall FundsTrace.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Un) { $u = Start-Process $Un.FullName -ArgumentList '/S' -Wait -PassThru; "uninstalled previous (data kept) exit=$($u.ExitCode)"; Start-Sleep 5 }
$i = Start-Process $Exe.FullName -ArgumentList '/S' -Wait -PassThru
"installed exit=$($i.ExitCode)"
$m = "$env:LOCALAPPDATA\Programs\FundsTrace\resources\backend\build-manifest.json"
if (-not (Test-Path $m)) { $i = Start-Process $Exe.FullName -ArgumentList '/S' -Wait -PassThru; "installed again exit=$($i.ExitCode)" }
(Get-Content -Raw $m | ConvertFrom-Json).codeIdentity | Format-List
"C:\ftqa bigcase=$(Test-Path C:\ftqa\bigcase.fundcase) p-big=$(Test-Path C:\ftqa\p-big) data-v2-big=$(Test-Path (Join-Path $App 'data-v2-big'))"
