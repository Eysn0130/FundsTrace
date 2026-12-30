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

## M22 CLI series · two orders, full history

The [raw numerical receipts and digests](evidence/cli_series.json) come from
the frozen `45d5ddae4a68d3425ce01b1b5a3a8c856db098af` series with the
`4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3`
Rust executable. Each arm used Qwen3.5-9B, b12548 on CPU and a real local
Harness session pair. The input is a 13-turn phrase recall test with a
switch and return. No tool grant or financial inference. All six runs
completed with the same 13 answers, history and requested token budgets.
Two fresh model starts per strategy, 14,404 prompt and 416 generated
tokens each, no timeouts, OOMs or survivors. Values below pool 26 turns
per strategy. Wall throughput includes verification, startup and cleanup.

| Strategy | CLI first P50 / P95 s | Final P50 / P95 s | Correct/min | CPU s/correct | Cached tokens | Peak tree GiB |
|---|---:|---:|---:|---:|---:|---:|
| A · buffered | 27.32 / 56.53 | 27.32 / 56.54 | 1.96 | 113.35 | 0 | 9.47 |
| B · streaming | 24.24 / 64.43 | 28.30 / 69.74 | 1.77 | 126.02 | 0 | 9.48 |
| C · scoped streaming | 7.15 / 44.44 | 11.38 / 48.61 | 3.79 | 56.67 | 9,578 | 10.05 |

Each arm was run in the order A B C then C B A. The second B overlaps
FT25 source registration checks, including 32.21 CPU seconds for the
successful check. Keep this cost in the observed comparison. There is
substantial between-run variation. In order of collection the wall times
were 372.0, 405.9, 186.4, 225.3, 477.5 and 423.1 s. Scoped reuse spent
250.64 s in prefill across both repeats, compared with 629.77 s for A and
724.36 s for B. Decode totals stayed near 115 s. The 20 same-session
continuations on C saw first text P50 / P95 of 6.52 / 7.80 s. There were
zero cache hits on transitions. The slowest of four switches on C still
took 60.57 s to first text and 67.67 s to completion, worse than A.
The two cold starts and four switches are too few for a tail guarantee.
Streaming alone had a slower end-to-end tail here. Streaming exposes
provisional text before validation and must never publish a verdict or
execute a tool from a fragment. This experiment supports further scoped
text-only testing and gives no DSH investigation or business approval.

From the setup in [RUN.md](RUN.md), in a fresh private directory `d`,
reproduce at the frozen code and externally verified binary.

```sh
for pair in a1:buffered b1:uncached c1:scoped c2:scoped b2:uncached a2:buffered
do
  python3 -B "$P/isolate.py" "$R" "$d/cli20_${pair%:*}" cli_play "${pair#*:}" 8
done
python3 -B "$P/cli_report.py" "$d" cli20_a1 cli20_b1 cli20_c1 cli20_c2 cli20_b2 cli20_a2
```

## M22 mixed series · both orders

The [four-arm readback](evidence/ft25_mixed_queue.json) combines the
two retained arms with the reverse order from M73. Follow the
[reverse mixed commands](RUN.md#m22-reverse-mixed-order) at
`b2d91a6878981101100bf375c2b851bf15489be3`. The 45 M22 sources and
executable matched. Five checks passed and both initial receipts
reproduced exactly. The closed-loop service order and worker profiles
were unchanged. Native calls did not overlap.

| Whole series by strategy | Single worker | Resident |
|---|---:|---:|
| Terminal / correct / offered | 24 / 22 / 24 | 24 / 22 / 24 |
| Wall in initial then reverse order, s | 154.97, 169.15 | 121.47, 136.18 |
| Correct jobs per wall minute | 4.0726 | 5.1233 |
| CPU seconds per correct job | 32.80 | 27.95 |
| Host terminal P50 / P95, s | 70.50 / 167.99 | 59.06 / 134.96 |
| Queue P50 / P95, s | 67.14 / 166.89 | 58.00 / 133.97 |
| Chat first content P50 / max, s | 45.27 / 68.06 | 26.97 / 56.71 |
| Chat queue max, s | 38.71 | 48.88 |
| Lookup terminal P50, s | 35.49 | 40.66 |
| Index queue max, s | 167.99 | 134.96 |
| Starts / verification s / load s | 16 / 53.57 / 82.76 | 10 / 35.22 / 43.20 |
| Sampled tree peak, KiB | 9,701,096 | 11,291,200 |
| Cgroup max events | 3,900 | 1,229 |

Nearest ranks pool 24 offers per strategy. Each class has fewer
than 20 offers, so no class P95 here. The earlier four-chat tail
is a sample maximum. All four arms missed judge job 11. Identical
judge response hashes, embedding vectors, ranks and chat answer
digests. Raw chat replies differed on every comparison to first
serial, despite identical rendered prompts and token counts.
Each strategy used 1,344 chat prompt tokens, 48 generated tokens
and zero prefix hits. No timeouts, OOMs or survivors. Equal index
shares in every arm with at most one eligible skip.

The resident path gained 25.8% in correct job rate on this burst
while peak RSS rose 16.4%. Chat queue maximum and median lookup
completion both worsened. These are dependent repeats of one workload.
Keep residency opt-in with serial rollback. No business decision,
settlement rate or general latency guarantee follows.

## M22 process recovery and refusal checks

[Public recovery record](evidence/ft25_recovery.json) collected at
`8414f5eef874f2bdb0bf590d952efeb091becc12` with the frozen M22
executable and isolation sources. [Commands](RUN.md#m22-interruption-and-boundary-series).
The previous chat relay had the same executable but a different
launcher digest. It remains separate. Eight checks passed. The
projection reproduces exactly at SHA-256
`59cbbb501f5fcf8db1bb3f979e24c150a9d7f2a83f7ec921ade7063335482eca`.

| Private Linux suite | Wall s | CPU s | Tree peak KiB | Observed outcome |
|---|---:|---:|---:|---|
| Supervisor exit | 22.881 | 51.174 | 4,695,580 | 2 startup and 4 inference children collected, full restart matched both judge response digests |
| Missing D3 mount | 3.363 | 4.181 | 1,646,708 | Two startup failures, circuit open on third pair, unrelated embedding matched |
| Interruption and scheduling | 97.853 | 196.311 | 4,694,512 | All 27 expected outcomes, duplicate submission denied |
| Pair overrun | 14.519 | 16.143 | 4,609,924 | Both direct HTTP 500 hashes matched prior, supervised refusal without a vote |
| Lookup budgets | 9.522 | 13.795 | 1,651,676 | Batches 1, 2, 6 matched all rivals, counts and vectors. Both oversize requests refused |
| Chat overrun and withdrawal | 42.971 | 56.122 | 9,634,224 | Size refusal, then stale after one provisional fragment. No acceptance |
| Review overrun | 14.727 | 17.411 | 9,467,544 | Token budget refused without a fragment |

No survivor, OOM, or cgroup max event. In the 27-job series there
were eight normal returns, five stale, three invalid, one insufficient
memory, two cancellations, two timeouts, two pressure stops, one
worker failure, one preemption and two import holds. Pressure was
a reservation only. The two backlogged owners alternated in order
18, 20, 19, 21. Interactive lookup completed in 2.428 s including
preemption. Its native queue interval was 84.496 ms. The final index
job waited 20.008 s through the foreground grace period.

The 20 ms queued timeout has no separate elapsed field. The warm
50 ms in-flight timeout gave no result. The failure receipt reports
115 ms, versus 124 ms previously. The original supervisor
[removes workers before emitting the failure](src/main.rs#L267-L276).
It checks the deadline at delivery. Detection and reaping time
cannot be separated from that measurement. No tight notification
bound, successful service rate or adoption is implied.

## M82 · Exact dialogue repeats on the M22 worker

[Commands](RUN.md#m22-native-dialogue-readback) · [Observations](evidence/ft25_dialogue.json)
at SHA-256 `86b8d5b6da6b22d285e0ddee95f5f365e6bf318b6816bcc7fc67472fd802fd86`.
Same binary and workload in all four positions, one Qwen3.5-9B
process per cold arm. Wall time in order was 279.990, 114.782,
111.761 and 235.588 s. These are native conversational recall
tests on synthetic archive codes. The separate DSH and blind
review series have their own denominators.

| Per two runs | Uncached | Authorized prefix |
|---|---:|---:|
| Correct generated turns / completed | 24 / 24 | 24 / 24 |
| Stale refused before dispatch / offered | 2 / 2 | 2 / 2 |
| Host first content P50 / P95 s | 19.641 / 30.530 | 2.231 / 28.393 |
| Host final P50 / P95 s | 20.925 / 31.833 | 3.542 / 29.662 |
| Continuations first / final P50 s | 19.017 / 20.287 | 2.207 / 3.495 |
| Fresh scope transitions first / final P50 s | 20.789 / 22.101 | 20.437 / 21.748 |
| Actual hit turns / cache tokens | 0 / 0 | 16 / 6,264 |
| Prefill tokens / seconds | 9,822 / 446.018 | 3,558 / 160.599 |
| Generated tokens / decode seconds | 144 / 31.956 | 144 / 31.276 |
| Total load / verification seconds | 25.190 / 11.183 | 21.790 / 11.710 |
| Correct per wall minute | 2.793 | 6.356 |
| CPU seconds per correct | 79.748 | 32.974 |
| Peak sampled tree KiB | 9,767,232 | 10,550,116 |

Each policy includes two cold turns, 16 continuations and six
transitions. No group of fewer than 20 gets a P95. Full-turn
quantiles use nearest rank. No timeouts, reloads, surviving
workers or memory limit events. The cache only hit approved
continuations. No cache benefit was expected on the other eight.
The rendered token count stayed 9,822. Against the first arm,
only jobs 2 through 9 change request hashes under reuse. Input
bodies, rendered prompts, answer digests and correctness match
at every corresponding turn. All later response envelopes differ
in digest, including the uncached repeat. All four arms also match
the earlier respective input, request, rendered prompt and answer
digests. Four reader tests passed and the projection rebuilt exactly.

The repeat supports opt-in prefix reuse for this unchanged,
authorized scope at 8.0% higher peak memory. Cold time varied
substantially. Use uncached operation on an authorized switch or insufficient
cache headroom if admitted. Refuse stale requests.
There is no tool, financial or general review qualification here.

## M84 · Session and withdrawal verification on M22

[Commands](RUN.md#m22-session-and-interruption-verification) ·
[Session readback](evidence/ft25_sessions.json), SHA-256
`aa66e1117ec9e1aaefdceb479634ca213e0f6e49ab8158b2d9f26d7da909b0f0`.
All five positions closed with the original supervisor, stock worker
profiles and CLI. Both filtered records reproduced byte for byte.
The six session controls passed.

| Session contract | Correct / offered | Rank hits | Starts | Wall s | CPU s | Peak tree KiB | Correct per minute |
|---|---:|---:|---:|---:|---:|---:|---:|
| One-shot serial | 0 / 3 | 9 / 9 | 6 | 168.572 | 464.847 | 9,897,552 | 0 |
| One-shot resident | 0 / 3 | 9 / 9 | 2 | 109.311 | 352.525 | 11,523,260 | 0 |
| Persistent memory only | 3 / 3 | No retrieval | 1 | 67.816 | 193.407 | 9,860,008 | 2.654 |
| Persistent grounded | 10 / 10 | 6 / 6 | 2 | 389.757 | 1,444.038 | 11,546,952 | 1.539 |

**All six one-shot attempts failed.** Every rank matched, yet the
model skipped the original source tool every time. The gate withheld
delivery. Both policies had identical ordered histories, request
digests, retrieval results, zero calls to the witness, and the same
three `missing_source` refusals. Lower load time from 42.663 to
13.587 s earns no credit on these attempts. Their cost per correct
response remains undefined.

The persistent CLI used a separate contract with two interleaved
cases. The grounded run made exactly two authorized calls, supplied
both original citations and answered all eight subsequent recalls.
Both vector digests, all 12 rendered Qwen prompts and all ten answer
hashes match the earlier corresponding records. The history digest
changed on **all ten** grounded turns. The history includes tool
messages. The retained hashes cannot isolate each changed byte.
Each new prompt was checked against the owning case's actual current
history. Memory-only history and answer digests all matched.
The first-case lookup lengths across clients differ (658 and 642
bytes). No speed comparison across contracts is valid.

| Clock or usage | Memory only | Grounded |
|---|---:|---:|
| First upstream delta P50 / max s | 14.573 / 33.990 | 33.372 / 44.119 |
| Turn P50 / max s | 15.099 / 34.539 | 38.208 / 66.114 |
| Qwen prefill / decode tokens | 999 / 9 | 6,954 / 138 |
| Qwen prefill / decode seconds | 40.468 / 1.552 | 324.692 / 33.618 |
| CPU seconds per correct turn | 64.469 | 144.404 |

First delta can be tool output framing or content. Neither establishes
time to a verified answer. No P95 at these sample sizes. Zero prompt
hits, process survivors, timeouts or cgroup max events in these four
positions. One-shot first delta clocks were unavailable.

### Interruption and single blind retry

[Separate receipt](evidence/ft25_interruption.json), SHA-256
`4fa11eb16e3c5eafc1de1d2d8bacaec7065d55209bb663d96ab4283cb5ad7882`.
One 360-second window covered preemption, foreground, withdrawal,
reissue and terminal validation. The first review was preempted
after 21.695 s with zero completed legs. The correct cited foreground
answer took 62.825 s, with first upstream delta at 37.782 s.
A different tool call executed under a live permission and its
result was withheld on withdrawal. The host erased history and
rejected a stale request. No terminal or first delta time was
recorded for the revoked turn. The one permitted tool-free retry
used the original review input with a new binding. Its 36.582 s included
19.213 s in the queue. It repeated the prior **incorrect** answer. No implicit retry.

Seven submissions including the invalid offer. Two Qwen starts.
The sequence consumed 144.799 s with 215.201 s remaining. Capsule
wall was 148.531 s, CPU 377.182 s and peak tree 10,003,488 KiB.
No survivor, memory limit event or adoption. Three withdrawal
and retry controls passed. This experiment is independent of the
1,800-second investigations and supplies no new proposal authority.

## M88 · One development disagreement through both DSH stages

[Commands](RUN.md#m22-original-disagreement--controlled-21-readback)
and [six-arm evidence](evidence/ft25_development_chain.json),
SHA-256 `b759c80976221439e47cc48bbfb19936443db3d8d024ebcd28112d99b6f7ee3f`.
This is the original 752-byte synthetic disagreement on M22. All
six blind answers and all six source-backed answers matched independent
readback. Every formal disposition stayed **unresolved**. No adoption
or measured financial write. One question in two orders of execution
does not establish a tail estimate or general improvement.

| Position | Wall s | d1 / d3 native s | Overlap s | Blind s | Investigation s | Remaining s |
|---|---:|---:|---:|---:|---:|---:|
| Direct A | 148.195 | 1.837 / 7.413 | 0 | 15.454 | 89.774 | 1,656.68 |
| Serial A | 138.416 | 1.828 / 7.739 | 0 | 34.679 | 82.114 | 1,665.96 |
| Paired A | 137.585 | 4.270 / 12.044 | 4.269 | 32.991 | 83.260 | 1,666.83 |
| Paired B | 136.687 | 3.448 / 10.192 | 3.448 | 34.218 | 83.713 | 1,667.58 |
| Serial B | 156.464 | 2.391 / 7.830 | 0 | 38.507 | 95.839 | 1,647.22 |
| Direct B | 138.557 | 2.122 / 8.330 | 0 | 15.485 | 81.992 | 1,665.71 |

The [direct adapter](flow.py) loads Qwen before starting its blind
clock. Supervised blind calls include lazy startup. Use full wall for
the primary comparison. Serial pair receipts took 17.242 / 18.416 s,
paired 16.909 / 14.485 s including launches. Their native legs did
overlap and each took longer with two threads. Queue times for those
four pairs were all below 0.06 ms.

| Two repeats | Consistent finals per wall min | CPU s per consistent final | Qwen prefill / decode s | Peak tree KiB |
|---|---:|---:|---:|---:|
| Direct | 0.41848 | 460.38 | 162.355 / 36.418 | 9,904,372 |
| Serial | 0.40695 | 481.81 | 176.103 / 35.888 | 9,932,816 |
| Paired | 0.43752 | 443.04 | 158.762 / 36.046 | 9,924,460 |

The paired final rate was 4.5% above direct here. The spread between
the direct controls and the 17.341 s difference in total Qwen prefill
between serial and paired warrant caution. Retain the serial fallback.
The first direct control recorded 1,224 cgroup memory maximum events.
Other arms recorded zero. No OOMs, survivors or timeouts.

* Identical d1 and d3 responses, probability digests, confidence and
  choices against both first direct and historical direct. The judges
  disagreed every time, using 201 and 404 input tokens and no output
  tokens. No cross-contract threshold transfer.
* One tool-free blind pass, one original source delivery and a final
  call with tools withdrawn per position. Every position used 2,072
  Qwen prompt tokens, 71 generated and zero cached. All rendered
  prompts, ID-mapped requests, ordered evidence and answer digests
  matched. All later raw Qwen response digests and the second
  investigation request digest differed against first direct.
* All three original rivals and source locations remained present.
  Scale two, 24,689 CNY and 12,345 EUR **minor units**. Independent
  readback took 0.578 to 1.227 ms. Both serial positions also passed
  the unmodified earlier reader. Four observer controls and exact
  reproduction of the six-arm projection passed.

## M91 · M22 development pilot

All eight positions closed before reveal. See [the complete public
projection](evidence/ft25_panel_pilot.json) and [the reader correction](RUN.md#m91--versioned-m22-post-run-readback).
Each mode offered 12 pairs from the same three originals, both
choice orders and two visits. Each started both judges twice.
The 13 original records reconcile at scale two. EUR has 3 records
and 14940 minor units, GBP has 8 and 10515711, JPY has 2 and
2628928. Original input and reversal counts remain separate.

| Mode | Both correct/min including verification | Child CPU s per correct pair | Host P50 / max s | Cold P50 / warm P50 s | Peak sampled tree KiB |
|---|---:|---:|---:|---:|---:|
| Direct control | 2.2198 | 91.1174 | 17.129 / 25.445 | 21.032 / 17.036 | 4744532 |
| Rust serial | 2.0970 | 98.5416 | 17.698 / 25.176 | 21.695 / 17.502 | 4783344 |
| Rust 1+3 | 2.1741 | 86.5088 | 18.548 / 21.562 | 20.792 / 18.425 | 4782276 |
| Rust 2+2 | 2.0613 | 77.5723 | 19.044 / 24.652 | 20.627 / 18.640 | 4783820 |

Direct was fastest on this small pilot. Both Rust pairs overlapped
all 12 calls. The 2+2 split used the least measured child CPU per
correct pair but took longest overall. The launcher-level 0.005 to
0.006 CPU seconds for 216 to 233 wall seconds exclude most work.
The table uses only the independently captured in-namespace child
CPU counter. Two cold and ten warm timings cannot support a reliable
tail comparison. The stored nearest-rank P95 here is the maximum.

The 4808 D1 and 8368 D3 input tokens per mode produced zero output
tokens. All responses matched control bytes, probabilities, choices,
confidence and both threshold comparisons. No option flip, timeout,
reclaim or survivor. Every mode returned both answers correctly on
8 of 12 pairs. All four mandatory abstention offers were missed by
both judges and remained weak. The two proposals per mode agreed
with source truth. Zero wrong proposals and zero formal adoptions.
The misses remain in the denominator. Settlement cost is undefined.
No change to defaults, calibration or adoption authority.

## M93 · Fresh campaign stopped without reveal

The original M22 commitment at
[599ae56c694eb572662f23087a26cb4ed0ee5ad1](evidence/frozen.json)
still matches both private copies. Collection started. On recovery,
the collector and workers were absent. Thirteen ordered position
directories existed. The first twelve had stamps. Position 13 had
neither a completion stamp nor a failure marker. The remaining 67
positions had no attempt. This establishes an **incomplete campaign**.
The cause is unknown. There is no basis for a timeout, rejection,
terminal correctness, financial action or speed claim. Preserve the
full registered denominator of 80 positions and 576 offered pairs.

[The original collector](holdout.py#L137) prohibits continuing at an
existing directory without a stamp. No replacement, new reveal, early
scoring, change to the commitment or rerun. The [pilot](#m91--m22-development-pilot)
is separate. The future V9 queue trial has different inputs, a separate
commitment and a different question. It cannot fill this gap.

Use the read-only [boundary check](ft25/panel_boundary.py) with the
original store. It uses only the public commitment, matching spec copies,
directory and marker names and opaque stamp hashes. It never descends
into a position. The digest of the concatenated ordered lowercase stamp
SHA-256 strings without separators is
`1d7214ca0639030d00a2630d94caeafa739bf4b7d1a9210dcde96c198110e7a2`.
The final stamp digest is
`69002570e587fdf9127334db0980d584fc3ac55dd6a962304b731e912e133921`.
This is a metadata check only. Outcome remains null.

```sh
python3 -B "$P/ft25/test_panel_boundary.py"
python3 -B "$P/ft25/panel_boundary.py" "$R"
```
