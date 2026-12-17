# Evidence only: probe runner state.
'--- times'; Get-Content C:\ft-probe\times.txt -ErrorAction SilentlyContinue
'--- e-d1'; Get-Content C:\ft-probe\e-d1.txt -Tail 8 -ErrorAction SilentlyContinue
'--- e-d3'; Get-Content C:\ft-probe\e-d3.txt -Tail 8 -ErrorAction SilentlyContinue
'--- files'; Get-ChildItem C:\ft-probe -File | ForEach-Object { '{0} {1} {2}' -f $_.Name, $_.Length, $_.LastWriteTime.ToString('HH:mm:ss') }
'--- python'; Test-Path C:\ft-probe\py\tools\python.exe
'--- processes'
Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'powershell.exe','python.exe','funds-trace-llama-server.exe' } |
  ForEach-Object { '{0} {1} {2} {3}' -f $_.ProcessId, $_.ParentProcessId, $_.Name, ($_.CommandLine -replace '.{0,0}(--model \S+).*','$1').Substring(0, [math]::Min(160, $_.CommandLine.Length)) }
