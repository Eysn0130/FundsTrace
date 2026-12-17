# Evidence only: model and engine processes now (alias, start time, working set), system free memory.
(Get-Date).ToUniversalTime().ToString('HH:mm:ss') + 'Z'
Get-CimInstance Win32_Process | Where-Object { $_.Name -in 'funds-trace-llama-server.exe','fundstrace-kb.exe','funds-trace-backend.exe' } | ForEach-Object {
  $alias = if ($_.CommandLine -match '--alias\s+(\S+)') { $Matches[1] } else { '' }
  $p = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue
  '{0} {1} {2} start={3} ws={4}MiB' -f $_.ProcessId, $_.Name, $alias, $p.StartTime.ToUniversalTime().ToString('HH:mm:ss'), [math]::Round($p.WorkingSet64/1MB)
}
'free=' + [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1024) + 'MiB'
