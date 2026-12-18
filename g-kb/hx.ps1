# Evidence only: files written in the last 10 min under FundsTrace app folders (synthetic library only), and tails of Harness/review logs.
$roots = (Join-Path $env:APPDATA 'FundsTrace\data-v2'), (Join-Path $env:APPDATA 'FundsTrace\logs'), (Join-Path $env:LOCALAPPDATA 'FundsTrace'), (Join-Path $env:APPDATA 'FundsTrace\agent-workbench')
$f = Get-ChildItem $roots -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) -and $_.FullName -notmatch '\\(originals|files)\\|weknora\.db' }
$f | Sort-Object LastWriteTime | Select-Object -Last 25 | ForEach-Object { '{0} {1} {2}' -f $_.LastWriteTime.ToString('HH:mm:ss'), $_.Length, $_.FullName.Substring(3) }
'---- harness/review lines'
$f | Where-Object { $_.Extension -in '.log','.jsonl','.txt' -and $_.Name -ne 'events.jsonl' } | ForEach-Object {
  Get-Content $_.FullName -Tail 300 | Select-String -Pattern 'dsh|harness|review|exit|appcontainer|sandbox|denied|error' | Select-Object -Last 6 |
    ForEach-Object { '[' + $_.Filename + '] ' + $_.Line.Substring(0, [math]::Min(230, $_.Line.Length)) }
}
