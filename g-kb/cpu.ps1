# Evidence only: CPU seconds of FundsTrace processes sampled 10 s apart, plus recent log lines naming review/knowledge/agent state.
$n = 'funds-trace-llama-server','funds-trace-backend','fundstrace-kb','FundsTrace','fundstrace-review-node','node'
$a = @{}; Get-Process -Name $n -ErrorAction SilentlyContinue | ForEach-Object { $a[$_.Id] = $_.CPU }
Start-Sleep 10
Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'llama|backend|fundstrace|node' } | ForEach-Object {
  $p = Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue
  $alias = if ($_.CommandLine -match '--alias\s+(\S+)') { $Matches[1] } else { '' }
  '{0} {1} {2} cpu10s={3:n1} ws={4}MiB' -f $_.ProcessId, $_.Name, $alias, ($p.CPU - $a[$_.ProcessId]), [math]::Round($p.WorkingSet64/1MB)
}
'---- recent log lines'
Get-ChildItem (Join-Path $env:APPDATA 'FundsTrace') -Recurse -Include *.log,*.jsonl -ErrorAction SilentlyContinue |
  Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) -and $_.FullName -notmatch 'data-v2-big' } | ForEach-Object {
    "== $($_.FullName.Substring($env:APPDATA.Length)) $($_.Length)"
    Get-Content $_.FullName -Tail 400 | Select-String -Pattern 'review|reject|refus|denied|unavailable|yield|pause|wiki|agent|harness|error|warn' | Select-Object -Last 12 | ForEach-Object { $_.Line.Substring(0, [math]::Min(220, $_.Line.Length)) }
  }
