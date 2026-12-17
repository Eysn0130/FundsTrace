# Evidence only: move the #384 install from the Chinese path to the default path (data kept).
$Exe = Get-ChildItem 'C:\ft-cand\k384\x' -Recurse -Filter 'FundsTrace-*.exe' | Select-Object -First 1
Get-Process FundsTrace -ErrorAction SilentlyContinue | ForEach-Object { [void]$_.CloseMainWindow() }
Start-Sleep 8
$Un = Get-ChildItem 'C:\*\FundsTrace\Uninstall FundsTrace.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
if ($Un) { $u = Start-Process $Un.FullName -ArgumentList '/S' -Wait -PassThru; "uninstalled chinese-path exit=$($u.ExitCode)"; Start-Sleep 5 }
$i = Start-Process $Exe.FullName -ArgumentList '/S' -Wait -PassThru
"installed default exit=$($i.ExitCode) exe=$(Test-Path "$env:LOCALAPPDATA\Programs\FundsTrace\FundsTrace.exe")"
