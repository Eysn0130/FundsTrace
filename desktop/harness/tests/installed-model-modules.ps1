# The isolated installer test owns the only model processes on this hosted runner.
$ErrorActionPreference = 'Stop'
if ($env:RUNNER_ENVIRONMENT -ne 'github-hosted') { throw 'Disposable runner required' }
$dir = Join-Path $env:RUNNER_TEMP 'FTModelTest\resources\llama'
$exe = Join-Path $dir 'funds-trace-llama-server.exe'
$servers = @(Get-Process -Name 'funds-trace-llama-server' -ErrorAction SilentlyContinue)
if ($servers.Count -ne 2) { throw 'The two first models must be running' }
foreach ($server in $servers) {
    if ($server.Path -ne $exe) { throw 'Unexpected program location' }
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
Write-Output 'FTQA two installed CPU processes, all application and system module directories verified'
