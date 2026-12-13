# The isolated installer test owns the only model processes on this hosted runner.
param([Parameter(Mandatory)][ValidateSet('ReviewCompleted','Stopped')][string]$Step)
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'Disposable runner required' }
$dir = Join-Path $env:RUNNER_TEMP 'FTModelTest\resources\llama'
$exe = Join-Path $dir 'funds-trace-llama-server.exe'
$servers = @(Get-Process -Name 'funds-trace-llama-server' -ErrorAction SilentlyContinue)
if (Get-Process -Name 'fundstrace-review-node' -ErrorAction SilentlyContinue) {
    throw 'The completed review left its Node process running'
}
if (Get-ChildItem -LiteralPath ([IO.Path]::GetTempPath()) -Filter 'funds-trace-official-review-*' -Force) {
    throw 'The completed review left a temporary workspace'
}
if ($Step -eq 'Stopped') {
    if ($servers.Count) { throw 'Model servers remained after application exit' }
    $root = (Join-Path $env:RUNNER_TEMP 'FTModelTest') + '\'
    if (Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) }) {
        throw 'An installed application process remained after exit'
    }
    Write-Output 'FTQA application, models and review workspace retired'
    exit 0
}
if ($servers.Count -ne 3) { throw 'Both first models and the reviewer must be running' }
$roles = [Collections.Generic.HashSet[string]]::new()
foreach ($server in $servers) {
    if ($server.Path -ne $exe) { throw 'Unexpected program location' }
    $command = (Get-CimInstance Win32_Process -Filter "ProcessId=$($server.Id)").CommandLine
    if ($command -cnotmatch '\s--alias\s+(d1-2b|d3-nano|qwen35-4b)\s' -or -not $roles.Add($Matches[1])) {
        throw 'A model role is missing, unknown or duplicated'
    }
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
}
Write-Output 'FTQA three distinct model roles, all application and system module directories verified'
