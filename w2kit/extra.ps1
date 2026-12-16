# Two follow-ups on the acceptance PC after the third run (administrator session):
#  1) item 6, the loopback-exemption self-check, run directly so its output is visible;
#  2) item 9 with a valid positive control: WER is switched off by machine policy on this image,
#     so it is switched on for the crash pair only and put back exactly as it was.
$ErrorActionPreference = 'Continue'
$Root = 'C:\ft-w2'; $Work = Join-Path $Root 'work3'
$Py = Join-Path $Work 'py\tools\python.exe'; $Repo = Join-Path $Work 'repo'; $Kit = Join-Path $Root 'kit-new'
$Staged = Join-Path $env:LOCALAPPDATA 'Programs\FundsTrace 复审\resources'
$Out = Join-Path $Work 'extra'
New-Item -ItemType Directory -Force $Out | Out-Null
Set-Location $Repo
& $Py (Join-Path $Kit 'w2_run.py') --repo $Repo --resources $Staged --out $Out --label tree --phases tree
$Tree = Get-Content -Raw (Join-Path $Out 'tree\tree.json') -Encoding UTF8 | ConvertFrom-Json
$env:FUNDS_TRACE_REVIEW_FILES = $Tree.files; $env:FUNDS_TRACE_REVIEW_NODE = $Tree.node
& $Py -m pytest tests/test_official_review_runtime.py -q -p no:cacheprovider -rA -k loopback 2>&1 | Tee-Object -FilePath (Join-Path $Out 'loopback.txt')
Write-Host "LOOPBACK_EXIT $LASTEXITCODE"
& CheckNetIsolation.exe LoopbackExempt -s 2>&1 | Tee-Object -FilePath (Join-Path $Out 'loopback-exemptions-after.txt')

$Policy = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Windows Error Reporting'
$Before = (Get-ItemProperty -LiteralPath $Policy -Name Disabled -ErrorAction SilentlyContinue).Disabled
Write-Host "WER_POLICY_DISABLED_BEFORE $Before"
try {
    Set-ItemProperty -LiteralPath $Policy -Name Disabled -Value 0 -Type DWord
    & $Py (Join-Path $Kit 'w2_run.py') --repo $Repo --resources $Staged --out $Out --label crash-wer-on --phases crash
} finally {
    if ($null -eq $Before) { Remove-ItemProperty -LiteralPath $Policy -Name Disabled -ErrorAction SilentlyContinue }
    else { Set-ItemProperty -LiteralPath $Policy -Name Disabled -Value $Before -Type DWord }
    Write-Host "WER_POLICY_DISABLED_AFTER $((Get-ItemProperty -LiteralPath $Policy -Name Disabled -ErrorAction SilentlyContinue).Disabled)"
}
Get-Content -Raw (Join-Path $Out 'crash-wer-on\crash.json')
