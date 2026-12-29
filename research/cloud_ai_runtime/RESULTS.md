# CPU results and limits

All timings in this report are isolated Linux CPU observations on public
weights and synthetic requests. There is no financial write path, desktop
acceptance, GPU measurement or authority to change the production defaults.
Use [RUN.md](RUN.md) for the drivers. The numbers below refer to individual
workloads. They do not predict performance on customer data.

## Native multi-turn dialogue

The pinned 32K Qwen server evaluated two uncached and two explicitly scoped
runs in uncached / scoped / scoped / uncached order. Each run had a cold
first request, eight same-grant continuations and three scope transitions.
The host also offered one stale turn per run which had to fail before model
dispatch. The server reports actual reused prompt tokens. The host checks
the entire transcript, model identity, content fragments, completion,
answer and grant before acknowledging a reusable prefix.

| Pooled across two runs per arm | Uncached | Scoped |
|---|---:|---:|
| Correct accepted turns | 24 / 24 | 24 / 24 |
| Correct per minute including cold launch and cleanup | 2.69 | 6.16 |
| Child CPU seconds per correct | 83.00 | 34.08 |
| First provisional content P50 / P95, s | 18.57 / 30.83 | 2.32 / 29.34 |
| Final reply P50 / P95, s | 19.91 / 32.26 | 3.68 / 30.70 |
| Same-grant follow-up first content P50 / P95, s | 16.70 / 28.74 | 2.30 / 2.50 |
| Total observed wall seconds | 535.58 | 233.85 |
| Sampled process tree peak, KiB | 9,772,524 | 10,550,220 |
| Rendered prompt / cache hits / generated tokens | 9,822 / 0 / 144 | 9,822 / 6,264 / 144 |
| Reloads within session / hits across changes | 0 / 0 | 0 / 0 |

[Raw timing fields and hashes](evidence/repeats.json) and
[pooled results](evidence/dialog_summary.json) use nearest ranks. All answers
match. Arithmetic uses complete arm wall time for throughput, including
the denied attempt. First content is at the synthetic host pipe, provisional
until success. Uncached arms varied from 239.05 to 296.53 seconds. Both
scoped arms were faster on this fixed workload. The lower prefill count and
similar prefill rates explain much of the difference. Cold builds, short
answers and repeated questions limit generalization. Peak RSS grew. General
first-content tail improvement was small, with one scoped cold turn slower
than the first uncached cold turn. Keep reuse opt-in, restricted to plain
chat and a verified, complete continuation.

## Host-managed histories with DSH and retrieval

[Original A/B/A comparison](evidence/sessions.json) includes three questions
per arm. Each used a disposable official CLI process, the same nine prior
user/assistant pairs in its opening text, the trusted SkillRegistry instruction
and a real six-item embedding batch on the selected edition. The unmodified
CLI request was checked before enabling the single witness call. All requests,
token counts, ranks and vector digests matched across the two arms. The
models tried to answer without a source read on every turn. No tool was
executed. The gate refused all six replies before delivery. There is no
accepted answer or answer parity claim for those rejected events.

| Mode | Starts | Rank hits | Accepted | Sum of turns, s | P50 / P95, s | Peak tree KiB |
|---|---:|---:|---:|---:|---:|---:|
| Serial | 6 | 9 / 9 | 0 / 3 | 172.24 | 49.28 / 74.65 | 9,895,288 |
| Resident | 2 | 9 / 9 | 0 / 3 | 132.38 | 40.27 / 62.30 | 11,530,180 |

Both have zero correct cited answers per minute. Less loading here only
shortens a rejected path. The extra resident memory is a real cost.
Labels, denominators and failures remain fixed if a new experiment succeeds.
