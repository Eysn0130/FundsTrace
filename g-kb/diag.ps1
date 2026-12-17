# Evidence only: what the knowledge base wrote recently (synthetic acceptance library).
$k = Join-Path $env:APPDATA 'FundsTrace\data-v2\knowledge'
Get-ChildItem $k -Recurse -File -ErrorAction SilentlyContinue | Where-Object LastWriteTime -gt (Get-Date).AddMinutes(-15) |
  Sort-Object LastWriteTime | Select-Object -Last 20 | ForEach-Object { '{0} {1} {2}' -f $_.LastWriteTime.ToString('HH:mm:ss'), $_.Length, $_.FullName.Substring($k.Length) }
'---- server.log tail'
Get-ChildItem $k -Recurse -Filter server.log -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName.Substring($k.Length); Get-Content $_.FullName -Tail 25 }
