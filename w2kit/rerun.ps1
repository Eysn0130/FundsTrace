# Second pass on the acceptance PC after kit fixes: the bundle and the installer are already here.
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-w2'
$New = Join-Path $Root 'kit-new'
if (Test-Path $New) { Remove-Item $New -Recurse -Force }
New-Item -ItemType Directory $New | Out-Null
foreach ($Name in 'bootstrap_w2.ps1', 'run_w2.ps1', 'w2_run.py', 'w2_exec.py', 'w2_probe.cjs') {
    Invoke-WebRequest -UseBasicParsing -Headers @{ Accept = 'application/vnd.github.raw' } -OutFile (Join-Path $New $Name) `
        "https://api.github.com/repos/Eysn0130/FundsTrace/contents/w2kit/$($Name)?ref=claude/w2-kit-dryrun2"
}
Add-Type -AssemblyName System.IO.Compression.FileSystem
$Kit = Join-Path $Root 'bundle\kit.zip'
Remove-Item $Kit -Force
[IO.Compression.ZipFile]::CreateFromDirectory($New, $Kit)
$Setup = Get-ChildItem (Join-Path $Root 'candidate') -Recurse -Filter 'FundsTrace-*.exe' | Sort-Object Length -Descending | Select-Object -First 1
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $New 'bootstrap_w2.ps1') -Bundle (Join-Path $Root 'bundle') -Installer $Setup.FullName -Work (Join-Path $Root 'work3') -Uninstall
$Run = Get-ChildItem (Join-Path $Root 'work3\out') -Directory | Sort-Object Name | Select-Object -Last 1
Write-Host "RUN $($Run.FullName)"
