# Evidence only: listening addresses of the product's processes.
$names = 'FundsTrace','funds-trace-backend','funds-trace-llama-server','fundstrace-kb','fundstrace-review-node','node'
$ids = @{}; Get-Process -Name $names -ErrorAction SilentlyContinue | ForEach-Object { $ids[$_.Id] = $_.Name }
Get-NetTCPConnection -State Listen | Where-Object { $ids.ContainsKey([int]$_.OwningProcess) } |
  ForEach-Object { '{0} {1}:{2}' -f $ids[[int]$_.OwningProcess], $_.LocalAddress, $_.LocalPort } | Sort-Object
Get-NetUDPEndpoint | Where-Object { $ids.ContainsKey([int]$_.OwningProcess) } | ForEach-Object { 'UDP {0} {1}:{2}' -f $ids[[int]$_.OwningProcess], $_.LocalAddress, $_.LocalPort }
