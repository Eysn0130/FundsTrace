# Step 8 of docs/knowledge/windows-acceptance.md: every 2 s, process memory and non-loopback TCP peers.
$names = 'FundsTrace','funds-trace-backend','funds-trace-llama-server','fundstrace-kb','fundstrace-review-node','node'
$log = "$env:USERPROFILE\Desktop\kb-acceptance.csv"
while ($true) {
  $t = Get-Date -Format o
  $free = [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1024)
  foreach ($p in Get-Process -Name $names -ErrorAction SilentlyContinue) {
    $remote = (Get-NetTCPConnection -OwningProcess $p.Id -ErrorAction SilentlyContinue |
      Where-Object { $_.RemoteAddress -notin '127.0.0.1','::1','0.0.0.0','::' -and $_.State -ne 'Listen' } |
      ForEach-Object { "$($_.RemoteAddress):$($_.RemotePort)" }) -join ' '
    "$t,$($p.Name),$($p.Id),$($p.WorkingSet64),$($p.PrivateMemorySize64),$free,$remote" | Add-Content $log
  }
  Start-Sleep 2
}
