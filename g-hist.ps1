# Evidence only: answer-history independence for the two first-judge models (synthetic prompts, a6e6e6fc probe).
$ErrorActionPreference = 'Stop'
$Root = 'C:\ft-probe'; New-Item -ItemType Directory -Force $Root | Out-Null
$Py = Join-Path $Root 'py'
if (-not (Test-Path (Join-Path $Py 'tools\python.exe'))) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory('C:\ft-w2\bundle\python.3.11.9.nupkg', $Py)
}
$Python = Join-Path $Py 'tools\python.exe'
iwr -Headers @{Accept='application/vnd.github.raw'} 'https://api.github.com/repos/Eysn0130/FundsTrace/contents/scripts/model_cache_probe.py?ref=a6e6e6fc' -OutFile (Join-Path $Root 'model_cache_probe.py')
$Server = "$env:LOCALAPPDATA\Programs\FundsTrace\resources\llama\funds-trace-llama-server.exe"
$Models = "$env:LOCALAPPDATA\FundsTrace\models"
$Only = '0,3,6,9,12,15,18,21,24,27,30,32,34,36,38,39'
foreach ($m in @(@('d1', 'd1-2B-Q4_K_M.gguf'), @('d3', 'vllm-d3-nano-Q8_0.gguf'))) {
    Add-Content (Join-Path $Root 'times.txt') "$($m[0]) start $((Get-Date).ToUniversalTime().ToString('s'))Z"
    & $Python -I (Join-Path $Root 'model_cache_probe.py') --server $Server --model (Join-Path $Models $m[1]) --rows 25 --answer 32 --context 32768 --threads 4 --only $Only --history > (Join-Path $Root "h-$($m[0]).json") 2> (Join-Path $Root "e-$($m[0]).txt")
    Add-Content (Join-Path $Root 'times.txt') "$($m[0]) end $((Get-Date).ToUniversalTime().ToString('s'))Z exit=$LASTEXITCODE"
}
Add-Content (Join-Path $Root 'times.txt') 'ALL DONE'
