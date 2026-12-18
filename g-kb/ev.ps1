# Evidence only: last knowledge task-journal entries (op, status, reason; never the question) and recent backend log lines.
$k = Join-Path $env:APPDATA 'FundsTrace\data-v2\knowledge\events.jsonl'
Get-Content $k -Tail 15 | ForEach-Object { $_.Substring(0, [math]::Min(300, $_.Length)) }
'---- logs touched in last 5 min'
Get-ChildItem (Join-Path $env:APPDATA 'FundsTrace') -Recurse -File -Include *.log,*.jsonl,*.txt -ErrorAction SilentlyContinue |
  Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-5) -and $_.FullName -notmatch 'data-v2-big|Local Storage' } |
  ForEach-Object { '{0} {1} {2}' -f $_.LastWriteTime.ToString('HH:mm:ss'), $_.Length, $_.FullName.Substring($env:APPDATA.Length) }
