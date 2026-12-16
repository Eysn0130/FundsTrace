# P4: memory of the three local models with the product's own llama-server and start parameters
# (app/services/model_runtime.py PARAMETERS), all three resident at once, each after one synthetic request.
# Reads only; starts and stops its own processes; synthetic text only.
$ErrorActionPreference = 'Stop'
$Key = 'HKCU:\Software\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0'
$Install = (Get-ItemProperty $Key).InstallLocation
$Server = Get-ChildItem (Join-Path $Install 'resources\llama') -Filter '*llama-server.exe' | Select-Object -First 1
$Models = Join-Path $env:LOCALAPPDATA 'FundsTrace\models'
$Common = @('--host','127.0.0.1','--offline','--no-webui','--no-slots','--parallel','1','--no-cache-prompt','--gpu-layers','0','--device','none','--log-disable')
$Cores = [Environment]::ProcessorCount
$Roles = @(
  @{ role='d1-2b'; file='d1-2B-Q4_K_M.gguf'; ctx=8192; port=18431; extra=@('--batch-size','8192','--ubatch-size','8192') },
  @{ role='d3-nano'; file='vllm-d3-nano-Q8_0.gguf'; ctx=8192; port=18432; extra=@('--batch-size','8192','--ubatch-size','8192') },
  @{ role='qwen35-9b'; file='Qwen3.5-9B-Q4_K_M.gguf'; ctx=32768; port=18433; extra=@() })
function Avail { [math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory / 1MB, 2) }
$Report = [ordered]@{ os = (Get-CimInstance Win32_OperatingSystem).Caption; build = [Environment]::OSVersion.Version.Build
  total_gib = [math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1GB, 2); cores = $Cores
  server = $Server.Name; available_before_gib = (Avail); roles = @() }
$Procs = @()
try {
  foreach ($R in $Roles) {
    $W = Join-Path $Models $R.file
    if (-not (Test-Path $W)) { throw "missing weight $($R.file)" }
    $Args = @('--model', "`"$W`"", '--alias', $R.role, '--port', $R.port, '--threads', $Cores) + $Common + @('--ctx-size', $R.ctx) + $R.extra
    $P = Start-Process -FilePath $Server.FullName -ArgumentList $Args -WorkingDirectory $Server.DirectoryName -WindowStyle Hidden -PassThru
    $Procs += $P
    $Deadline = (Get-Date).AddSeconds(180)
    do { Start-Sleep 2; $ok = $false; try { $ok = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$($R.port)/health" -TimeoutSec 3).StatusCode -eq 200 } catch {} } until ($ok -or (Get-Date) -gt $Deadline)
    $Body = @{ model = $R.role; max_tokens = 16; temperature = 0; messages = @(@{ role = 'user'; content = ('synthetic row ' * 1500) + ' Answer: ok' }) } | ConvertTo-Json -Depth 4
    $t = Get-Date
    try { Invoke-RestMethod -Method Post "http://127.0.0.1:$($R.port)/v1/chat/completions" -ContentType 'application/json' -Body $Body -TimeoutSec 600 | Out-Null; $ans = 'ok' } catch { $ans = $_.Exception.Message.Substring(0, [Math]::Min(80, $_.Exception.Message.Length)) }
    $P.Refresh()
    $Report.roles += [ordered]@{ role = $R.role; ready = $ok; answer = $ans; seconds = [math]::Round(((Get-Date) - $t).TotalSeconds, 1)
      working_set_gib = [math]::Round($P.WorkingSet64 / 1GB, 2); private_gib = [math]::Round($P.PrivateMemorySize64 / 1GB, 2)
      peak_working_set_gib = [math]::Round($P.PeakWorkingSet64 / 1GB, 2); available_after_gib = (Avail) }
  }
  $Report.sum_private_gib = [math]::Round(($Procs | % { $_.Refresh(); $_.PrivateMemorySize64 } | Measure-Object -Sum).Sum / 1GB, 2)
  $Report.sum_working_set_gib = [math]::Round(($Procs | % { $_.WorkingSet64 } | Measure-Object -Sum).Sum / 1GB, 2)
  $Report.available_all_three_gib = (Avail)
} finally {
  foreach ($P in $Procs) { if (-not $P.HasExited) { Stop-Process -Id $P.Id -Force } }
  Start-Sleep 3
  $Report.available_after_stop_gib = (Avail)
}
$Report | ConvertTo-Json -Depth 4
