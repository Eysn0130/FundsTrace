# 8C16G cleanup approved by the maintainer 2026-12-16 14:58Z ("同意删除"): test copies and old files only.
# Keeps ft021-1213\case-validation-r9brst, Downloads\ft021qa, the newest 0.2.1 installer, %LOCALAPPDATA%\FundsTrace.
$ErrorActionPreference = 'Stop'
$Dl = Join-Path $HOME 'Downloads'
$Base = Join-Path $Dl 'ft021-1213'
"other sessions:"; (quser 2>$null) -join ' | '
"processes:"; @(Get-Process FundsTrace*, *llama*, python*, node* -ErrorAction SilentlyContinue | % Name) -join ','
$Targets = @()
foreach ($Pattern in 'perf-validation-*', 'near-validation-*', 'case-validation-*', 'combined-tests-*', 'isolate-current-*', 'new16-*', 'route-verified-*') {
  $Targets += Get-ChildItem -LiteralPath $Base -Directory -Filter $Pattern | Where-Object Name -ne 'case-validation-r9brst'
}
$Installers = @(Get-ChildItem -LiteralPath $Dl -File | Where-Object { $_.Name -like 'ft-*.exe' -or $_.Name -like 'FundsTrace-*.exe' } | Sort-Object LastWriteTime)
$Keep = $Installers | Select-Object -Last 1
$Targets += $Installers | Where-Object FullName -ne $Keep.FullName
foreach ($Dir in 'C:\ft-e0', 'C:\ft-w0', 'C:\ft-w2') { if (Test-Path -LiteralPath $Dir) { $Targets += Get-Item -LiteralPath $Dir } }
if (@(Get-ChildItem -LiteralPath 'C:\ft-w2' -Recurse -Force -Filter 'Registry.pol*' -ErrorAction SilentlyContinue).Count) { throw 'A policy backup is under C:\ft-w2; stopped.' }
"keep installer: " + $Keep.Name
$Freed = 0
foreach ($T in $Targets) {
  $Size = if ($T.PSIsContainer) { (Get-ChildItem -LiteralPath $T.FullName -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum } else { $T.Length }
  if ($T.PSIsContainer) { cmd /d /c rd /s /q ("\\?\" + $T.FullName) } else { Remove-Item -LiteralPath $T.FullName -Force }
  $Freed += $Size
  '{0,6:N1} GiB  {1}  gone={2}' -f ($Size / 1GB), $T.FullName.Replace($HOME, '~'), (-not (Test-Path -LiteralPath $T.FullName))
}
'deleted {0} items, {1:N1} GiB' -f $Targets.Count, ($Freed / 1GB)
'kept r9brst: ' + (Test-Path (Join-Path $Base 'case-validation-r9brst')) + '  kept ft021qa: ' + (Test-Path (Join-Path $Dl 'ft021qa')) + '  C:\ftqa: ' + (Test-Path 'C:\ftqa')
"r9brst files:"; Get-ChildItem -LiteralPath (Join-Path $Base 'case-validation-r9brst') -Recurse -File | % { '  {0}  {1:N0}' -f $_.Name, $_.Length }
"ft021qa top:"; Get-ChildItem -LiteralPath (Join-Path $Dl 'ft021qa') | % { '  {0}' -f $_.Name }
'free GiB: ' + [math]::Round((Get-PSDrive C).Free / 1GB, 1)
