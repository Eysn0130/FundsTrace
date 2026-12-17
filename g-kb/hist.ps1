# Evidence only: first-answer history independence (synthetic prompts, D1 probe cc25a574, --first).
$ErrorActionPreference = 'Continue'
$Root = 'C:\ft-probe'; New-Item -ItemType Directory -Force $Root | Out-Null
$Py = Join-Path $Root 'py'
if (-not (Test-Path (Join-Path $Py 'tools\python.exe'))) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory('C:\ft-w2\bundle\python.3.11.9.nupkg', $Py)
}
$Python = Join-Path $Py 'tools\python.exe'
iwr -Headers @{Accept='application/vnd.github.raw'} 'https://api.github.com/repos/Eysn0130/FundsTrace/contents/scripts/model_cache_probe.py?ref=cc25a574' -OutFile (Join-Path $Root 'model_cache_probe.py')
$Server = Get-ChildItem "$env:LOCALAPPDATA\Programs\FundsTrace\resources\llama\funds-trace-llama-server.exe", 'D:\*\FundsTrace\resources\llama\funds-trace-llama-server.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
$Models = "$env:LOCALAPPDATA\FundsTrace\models"
foreach ($m in @(@('d1', 'd1-2B-Q4_K_M.gguf'), @('d3', 'vllm-d3-nano-Q8_0.gguf'))) {
    Add-Content (Join-Path $Root 'times.txt') "$($m[0]) start $((Get-Date).ToUniversalTime().ToString('s'))Z"
    & $Python -I (Join-Path $Root 'model_cache_probe.py') --server $Server.FullName --model (Join-Path $Models $m[1]) --first --history --context 8192 --prompts 16 --rows 25 --threads 4 > (Join-Path $Root "h-$($m[0]).json") 2> (Join-Path $Root "e-$($m[0]).txt")
    Add-Content (Join-Path $Root 'times.txt') "$($m[0]) end $((Get-Date).ToUniversalTime().ToString('s'))Z exit=$LASTEXITCODE"
}
Add-Content (Join-Path $Root 'times.txt') 'ALL DONE'
