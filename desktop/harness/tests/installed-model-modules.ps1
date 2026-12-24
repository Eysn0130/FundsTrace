# The isolated installer test owns the only model processes on this hosted runner.
param([Parameter(Mandatory)][int]$OwnerProcess)
$ErrorActionPreference = 'Stop'
$install = Join-Path $env:RUNNER_TEMP 'FTModelTest'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or $env:GITHUB_ACTIONS -ne 'true' -or
    (Get-Process -Id $OwnerProcess).Path -ne (Join-Path $install 'FundsTrace.exe')) {
    throw 'Disposable runner and owned application required'
}
$backend = @(Get-CimInstance Win32_Process -Property ProcessId,ExecutablePath -Filter (
    "ParentProcessId=$OwnerProcess AND Name='funds-trace-backend.exe'"))
if ($backend.Count -ne 1 -or $backend[0].ExecutablePath -ne (Join-Path $install 'resources\backend\funds-trace-backend.exe')) {
    throw 'Expected one installed backend under this application'
}
$dir = Join-Path $install 'resources\llama'
$exe = Join-Path $dir 'funds-trace-llama-server.exe'
$servers = @(Get-Process -Name 'funds-trace-llama-server' -ErrorAction SilentlyContinue)
# Only the installed CPU launcher format is valid. Anchor the full argument
# list so an extra --alias or --model cannot override the observed pair.
$launch = '^(?:"[^"]+"|[^\s"]+) --model ("[^"]+"|[^\s"]+) --alias ([a-z0-9-]+)' +
    ' --port [1-9]\d{0,4} --threads(?: ([1-4])|-batch ([1-468]) --threads 4) --host 127\.0\.0\.1 --offline --no-webui --no-slots' +
    ' --parallel 1 --no-cache-prompt --cache-ram 0 --ctx-checkpoints 32 --fit off' +
    ' --ctx-size (8192|32768) --gpu-layers 0 --device none --log-disable' +
    '( --batch-size 8192 --ubatch-size 8192)?$'
$observed = foreach ($server in $servers) {
    if ($server.Path -ne $exe) { throw 'Unexpected program location' }
    $info = Get-CimInstance Win32_Process -Filter "ProcessId=$($server.Id)" -Property ParentProcessId,CommandLine
    if ($info.ParentProcessId -ne $backend[0].ProcessId -or $info.CommandLine -cnotmatch $launch) {
        throw 'Unexpected model parent or launch arguments'
    }
    $weight = $Matches[1].Trim('"')
    $role = $Matches[2]
    $reviewer = $role -ceq 'qwen35-9b'
    $window = if ($reviewer) { '32768' } else { '8192' }
    # The shared reviewer reads with a count of its own and writes with four on every computer.
    if ([bool]$Matches[4] -ne $reviewer) { throw 'Unexpected model workers' }
    if ($Matches[5] -cne $window -or [bool]$Matches[6] -eq $reviewer) { throw 'Unexpected model context or batch arguments' }
    $modules = @($server.Modules)
    $required = @('msvcp140.dll','vcruntime140.dll','vcruntime140_1.dll','libomp.dll','llama.dll')
    foreach ($name in $required) {
        if ($name -notin $modules.ModuleName) { throw 'A required DLL did not load' }
    }
    foreach ($m in $modules) {
        if ($m.ModuleName -in $required -or $m.ModuleName -match '^(llama|ggml|mtmd|funds-trace-)') {
            if ((Split-Path -Parent $m.FileName) -ne $dir) { throw 'A library loaded outside resources/llama' }
        } elseif (-not $m.FileName.StartsWith(($env:SystemRoot + '\'),[StringComparison]::OrdinalIgnoreCase)) {
            throw 'Unexpected system library location'
        }
    }
    [pscustomobject]@{ pid = $server.Id; parent = $info.ParentProcessId; alias = $role; weight = $weight }
}
# Captured by the journey, which checks exactly the roles and manifest paths
# required by this preview. Never print the command lines or library lists.
ConvertTo-Json -InputObject @{ backend = $backend[0].ProcessId; servers = @($observed) } -Depth 3 -EscapeHandling EscapeNonAscii -Compress
