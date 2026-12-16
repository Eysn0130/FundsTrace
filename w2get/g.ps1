# Fetch and install the trunk candidate on the acceptance PC (synthetic use only). Link valid for minutes.
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-g'; New-Item -ItemType Directory -Force $Root | Out-Null
& curl.exe -sS -L --retry 8 -o "$Root\cand.zip" 'https://productionresultssa31.blob.core.windows.net/actions-results/aad2f75a-2796-4002-babd-74c99f7542bf/workflow-job-run-1a5ff907-bcfb-5311-beba-2ff5dfb5a1ec/artifacts/1f8b442bb6868aa882c1c7d89d036c9e930a01ea930c6699e9003dafcd20b79e.zip?rscd=attachment%3B+filename%3D%22fundstrace-windows-x64-candidate-49784000091.zip%22&rsct=application%2Fzip&se=2026-12-16T12%3A59%3A10Z&sig=3ZU9eE0ViYUFXSjVRlR4lwmPoBnLn%2BBoVFKXrZkMbgw%3D&ske=2026-12-16T15%3A02%3A22Z&skoid=ca7593d4-ee42-46cd-af88-8b886a2f84eb&sks=b&skt=2026-12-16T11%3A02%3A22Z&sktid=398a6654-997b-47e9-b12b-9515b896b4de&skv=2025-11-05&sp=r&spr=https&sr=b&st=2026-12-16T12%3A49%3A05Z&sv=2025-11-05'
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path "$Root\cand") { Remove-Item "$Root\cand" -Recurse -Force }
[IO.Compression.ZipFile]::ExtractToDirectory("$Root\cand.zip", "$Root\cand")
$Exe = Get-ChildItem "$Root\cand" -Recurse -Filter 'FundsTrace-*.exe' | Select-Object -First 1
$Hash = (Get-FileHash $Exe.FullName).Hash
"bytes=$($Exe.Length) sha256=$Hash"
if ($Hash -ne '2ADD301D7D2620DDAE1BA5381D8EFBEB9BD96381BE8E05F0365213290C61D1FF') { throw 'not the candidate' }
"existing: $((Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\b56dd6f8-a8a1-5427-b970-3e6cc301a2c0' -ErrorAction SilentlyContinue).DisplayVersion)"
