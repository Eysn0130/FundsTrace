# P4 on the 16 GB PC: fetch the three pinned weights (ModelScope, manifest revisions, SHA-256 checked) into the
# app's own model folder, then run mem.ps1. Synthetic prompts only.
$ErrorActionPreference = 'Stop'
$Dir = Join-Path $env:LOCALAPPDATA 'FundsTrace\models'
New-Item -ItemType Directory -Force $Dir | Out-Null
$W = @(
  @('d1-2B-Q4_K_M.gguf','https://modelscope.cn/models/LiquidAI/d1-2B-GGUF/resolve/ace8031da47325da4d96fb02cfa46ce2cef1d6be/d1-2B-Q4_K_M.gguf','ADCA5789AD30AE6027E8E936749BB9F19673097492AB26FA1C5B69643CA50B4B'),
  @('vllm-d3-nano-Q8_0.gguf','https://modelscope.cn/models/ggml-org/vllm-d3-nano-GGUF/resolve/8a150f40468d8408be1664cb875e98560a7ed2f3/vllm-d3-nano-Q8_0.gguf','A4D7563D9622A4C34CC7276A3381C3E27A25BBF8D4C0F5EE2F1404FC89CE2AB9'),
  @('Qwen3.5-9B-Q4_K_M.gguf','https://modelscope.cn/models/unsloth/Qwen3.5-9B-GGUF/resolve/ae90f0d1c1be2b9250b0ef68265615f6fe3c777b/Qwen3.5-9B-Q4_K_M.gguf','03B74727A860A56338E042C4420BB3F04B2FEC5734175F4CB9FA853DAF52B7E8'))
foreach ($F in $W) {
  $Path = Join-Path $Dir $F[0]
  if (-not ((Test-Path $Path) -and (Get-FileHash $Path).Hash -eq $F[2])) {
    $t = Get-Date
    & curl.exe -sS -L --retry 8 -C - -o $Path $F[1]
    if ((Get-FileHash $Path).Hash -ne $F[2]) { Remove-Item $Path; throw "digest $($F[0])" }
    '{0} {1:N0} s' -f $F[0], ((Get-Date) - $t).TotalSeconds
  }
}
$a = 'https://api.github.com/repos/Eysn0130/FundsTrace/contents/w2get/mem.ps1?ref=claude/project-thread-3e703u'
& curl.exe -sSL -H 'Accept: application/vnd.github.raw' $a -o C:\ft-mem.ps1
$Before = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
powershell -ep bypass -File C:\ft-mem.ps1
$After = Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory
'committed GiB before/after-stop: {0:N2} / {1:N2}; commit limit {2:N2}' -f ($Before.CommittedBytes/1GB), ($After.CommittedBytes/1GB), ($After.CommitLimit/1GB)
Remove-Item C:\ft-mem.ps1
