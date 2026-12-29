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

## Mixed interactive and background jobs

The initial [seven-session burst](evidence/mixed20.json) placed four
independent native chat requests and two interactive lookups ahead of two
first-judge packets and four index jobs. The inputs and authority graph
are identical. Second chat turns and judge arrivals depend on completion
of earlier turns. This is a closed-loop test. The service order was
1, 3, 2, 3, 1, 2, 6, 7, 4, 5, 4, 5 for both runs.

| Initial paired observation | Serial | Resident |
|---|---:|---:|
| Terminal successes / offered | 12 / 12 | 12 / 12 |
| Correct / offered | 11 / 12 | 11 / 12 |
| Correct jobs per minute | 4.26 | 5.43 |
| Total wall time, s | 154.97 | 121.47 |
| First chat content at host P50 / P95, s | 37.38 / 56.21 | 24.94 / 38.24 |
| Index queue P50 / P95, s | 151.77 / 153.77 | 118.29 / 120.32 |
| Server starts including reloads | 8 | 5 |
| Tree RSS peak, KiB | 9,701,096 | 11,251,128 |
| Cgroup memory.max events | 0 | 1,229 |

Job 11 had the same incorrect judge result in both runs. All four chats
and six embedding requests retained their expected outputs. Only the two
equally backlogged index sessions are comparable for equal service. Each
completed twice and waited at most one eligible round. This small burst
says little about sustained overload. Index work waited through both higher
priorities and the foreground quiet period. No timeouts, survivors or OOM
kills occurred. Resident execution saved two Qwen reloads and one embedding
reload, at higher peak memory and with cgroup reclaim pressure. Keep the
single-worker path available. The burst does not support a general change.
