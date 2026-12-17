# Evidence only: step-8 CSV summary (peaks per process name, peak of the sum per sample, min free, remote peers).
$rows = Get-Content "$env:USERPROFILE\Desktop\kb-acceptance.csv" | ForEach-Object { $f = $_ -split ',', 7; [pscustomobject]@{T=$f[0]; Name=$f[1]; Pid=$f[2]; WS=[int64]$f[3]; Priv=[int64]$f[4]; Free=[int]$f[5]; Remote=$f[6]} }
'samples ' + $rows.Count + ' from ' + $rows[0].T + ' to ' + $rows[-1].T
$rows | Group-Object Name | ForEach-Object { '{0}: peak ws {1} MiB, peak private {2} MiB' -f $_.Name, [math]::Round(($_.Group | Measure-Object WS -Maximum).Maximum/1MB), [math]::Round(($_.Group | Measure-Object Priv -Maximum).Maximum/1MB) }
$sum = $rows | Group-Object T | ForEach-Object { [pscustomobject]@{T=$_.Name; WS=($_.Group | Measure-Object WS -Sum).Sum; Free=$_.Group[0].Free} } | Sort-Object WS -Descending | Select-Object -First 1
'peak sum ws {0} MiB at {1}, free then {2} MiB' -f [math]::Round($sum.WS/1MB), $sum.T, $sum.Free
'min free ' + ($rows | Measure-Object Free -Minimum).Minimum + ' MiB'
$r = $rows | Where-Object { $_.Remote }
'rows with a non-loopback peer: ' + @($r).Count
$r | Group-Object Name, Remote | Select-Object Count, Name, @{n='first';e={$_.Group[0].T}}, @{n='last';e={$_.Group[-1].T}} | Format-Table -AutoSize | Out-String -Width 220
