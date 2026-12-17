# Evidence only: first-answer history summaries (synthetic).
foreach ($m in 'd1','d3') {
  "==== $m"
  $j = Get-Content -Raw "C:\ft-probe\h-$m.json" | ConvertFrom-Json
  $j.summary | ConvertTo-Json -Compress -Depth 5
  foreach ($p in $j.runs.PSObject.Properties) {
    $v = $p.Value
    "{0}: independent={1} differing={2} fwd={3} back={4} between={5} mem={6}" -f $p.Name, $v.independent_of_history, (@($v.prompts_differing) -join ','), $v.fresh_vs_forward, $v.fresh_vs_backward, $v.fresh_vs_between, (@($v.memory_mib_forward) -join ',')
  }
}
