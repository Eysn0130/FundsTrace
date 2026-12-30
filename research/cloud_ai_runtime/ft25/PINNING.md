# V12 · CPU placement for independent first judges

## Registration

The [development comparison](LANES.md#v9-development-results--six-owners-per-wave)
showed a reversal. With one D1 and two D3 servers at one inference
thread each, both-correct throughput was 3.118 and 4.133 pairs/minute.
Serial reached 3.437 and 3.496. The three-process group used fewer CPU
seconds per correct pair and had a worse end-to-end P95. The gap was
visible in the native calls. The cause remains unknown.

On the [independent V9 draw](../evidence/ft25_lanes_fresh.json)
two D3 copies lost 17.15% and 23.40% in the same throughput measure
against the serial path. Three D3 copies gained 3.70% and 5.81% on
that draw, losing 1.27% and 4.08% on development. On the independent
draw their P95 improved by 3.46% but the median rose 24.53% and only
157 MiB remained above the reserved envelopes and guard at minimum.
The two-copy configuration is the object of a placement test because
of its order reversal and smaller footprint. No result here can
qualify the three-copy configuration or count the old draw again.

Test a fixed placement before the first input to a new worker. Keep
every earlier score and comparison separate. The [V4 study](TOPOLOGY.md)
tested four allowed CPUs for a different supervisor and task. Here the
unit is one complete server group per worker including its adapter.
The VM reports five eligible logical CPUs numbered 0–4, L2 lists
`0-1`, `2-3`, `4`, one NUMA node and four vCPUs of quota.
These guest reports do not identify the physical host topology.
Under [Linux thread affinity](https://man7.org/linux/man-pages/man2/sched_setaffinity.2.html),
a child inherits its caller's mask across fork and exec.
Check the kernel's effective masks. Do not change a running worker,
the collector, unrelated processes, global settings or the cgroup.

Run the following in order, then in exact reverse order. Give every
position new processes in its own private namespace. The last five
positions use one separately identified controller. The original
M22 and V9 positions measure interleaved controls for this experiment.
Never infer an improvement from an earlier absolute time.

| Name | Controller | D1 eligible | D3 first copy | D3 second copy |
| --- | --- | --- | --- | --- |
| serial | M22, four inference threads sequentially | all | all | absent |
| two | Original V9, one thread per worker | all | all | all |
| ambient | V12, same layout as two, no restriction | all | all | all |
| near0 | V12 | 4 | 0 | 1 |
| far0 | V12 | 4 | 0 | 2 |
| far1 | V12 | 4 | 3 | 1 |
| near1 | V12 | 4 | 3 | 2 |

In each near/far comparison, only the second D3 mask changes.
Across the mirrors, each family includes each of CPUs 0–3 once.
This design tests whole-group placement including helper activity.
It cannot isolate a cache, frequency, simultaneous multithreading,
thermal or background-load effect. Do not count a short first reply
as a faster complete pair. No physical card or Windows inference.

```sh
python3 -B "$P/ft25/test_pin_plan.py"
python3 -B "$P/ft25/pin_plan.py"
```

The [registered contract](pin_plan.py) including canonical trailing
newline has SHA-256
`bfcbef57fafe9cafb652def337aef0bdbc9b13861529f3a8aad6269eb60349de`.
Use the exact V9 [inputs, queues and clocks](LANES.md#registration-before-implementation).
Run the same 24 development requests, six owners per wave, including
reversals under new bindings. There are 336 offers and 47 comparisons.
No changes to model flags, cache, context, precision, evidence, request,
calibration, host limits, verifier or scoring contract. Never grant a
new deadline, retry a position or transfer V9 measurements. Freeze
every source, code and executable commitment before collecting.
An incomplete series remains closed. Record all refusals. No business
verification or financial adoption is available on this path.

### Confirmation rule

Use the same V9 readback accounting for every profile. An exact match
against serial on both visits is mandatory for all seven profiles.
Require all responses, tokens, probabilities, choices, confidence, both
gates, complete original evidence and routes unchanged. No pressure
event, timeout or surviving process. For a family to trigger confirmation,
both mirrors must each beat serial, original two and ambient on correct
pairs/minute **in both orders**. Each must also have lower CPU seconds per
correct pair and no higher arrival-to-verified P95 on the 48 offers
than each of these controls. Report every memory and fairness cost.

Only if a family passes, generate a separate 192-bit source draw,
independently audit it, freeze the commitment and repeat all seven
profiles in the same orders, three owners per wave. Never reuse an
earlier trial as the new confirmation. Apply the same criteria to the
independent set and require the same family. Retain serial as fallback.
There is no default change. Roll back by omitting this experiment.

## Isolated implementation

[ft25-pin](pin/Cargo.toml) uses the existing topology reader and
imports the V9 [process lifecycle](lanes/src/process.rs) directly.
The original Rust controller still issues the two-copy tickets and
joins the two roles. A placement is selected at controller startup.
It enters the boot digest with the executable and random nonce. No
request can supply or revise a placement.

Only the launcher thread calls the Linux affinity setter, on itself.
The original full mask is required before each creation and restored
before admission or any dispatch. The worker process and its helper
threads inherit the selected affinity. This includes the per-worker
pipe threads created inside the launch closure. An independent host
later checks the native process and adapter across every kernel task.
The supervisor also checks the effective worker masks after attachment,
at issue, callback and return. A changed roster during an observation,
missing task, stale worker, unexpected topology or failed restoration
is a refusal. These samples establish the observed masks at boundaries.
They cannot establish uninterrupted placement between samples.

The local development probe executed fifteen real thread creations
and fifteen injected creation failures across the five policies.
Each verified inheritance or refusal and the launcher's original mask
on return. Five Rust tests cover frames, topology, allowed profiles,
worker identity and the independent placement table. Five build
controls cover source and dependency closure, test counts, build
steps and unequal binaries. No model request is issued by these tests.
Use [pin_build.py](pin_build.py) to produce two independent offline
releases at the source revision, keeping the earlier binaries untouched.

## V12 verified build

Two independent offline builds at `f0557f4ccf3d0f6e6c0df5d6c7eec0dd009e1d1a`
produced a 1,427,456-byte Linux x86-64 executable. Both files and
the separately staged copy matched SHA-256
`1bf2b16b20d875155fd216cbea7f3458e5ba03f661074d845c9bf99ae7d1f8fa`.
The build step took 44.05 and 40.08 seconds in the two roots. Format,
tests and strict Clippy also passed independently. The
[release receipt](../evidence/ft25_pin_build.json) specifies
the source graph, lock, registry digests, target, Rust and Cargo
1.91.1, tool and linker identities, remapped virtual paths, flags,
commands, times and test counts. Timings vary between builds.
Check the binary identity separately from the receipt digest.
There is no inference credit for this check.

```sh
revision=f0557f4ccf3d0f6e6c0df5d6c7eec0dd009e1d1a
input="$P/evidence/ft25_pin_build.json"
pin=8639464581606d3a91bab5e9013bf38c73cbcbcdce3415932da544fa67f70e3c
python3 -B "$P/ft25/pin_build.py" verify "$revision" "$input" "$pin"
```

Append `"$R" first` only with the original paired build roots and
staged executable to verify their actual local contents.

## Operator and measurement

[The host](pin_live.py) wraps the original V9 delivery function.
Before returning either native leg, it checks the original controller,
process ancestry, worker birth and effective mask of each task. This
cost is included on all seven paths. Separately the new supervisor
checks each of the three groups at attachment and each leg on issue,
callback and delivery. The host repeats its own check on receipt.
Each completed visit therefore has 48 independent leg observations.
Preserve even a rejected observation without inferring the missing
answers. Refuse a changed binary, population or arm.

Run [the namespace probe](pin_smoke.py) at the launcher revision
before collection. The probe has no question, label or model dispatch.
Only a verified exercise of all five policies and refusal of an
unsupported worker layout permits this test to proceed. The isolated
guest can read its own inputs and static schedule. The audited truth,
other receipts, seed, scorer, compiler and source checkout stay outside.
Only selected read-only script files and binaries are mounted. No
purchase, business write or adoption interface exists.

Set `P=research/cloud_ai_runtime` from the repository root. Use a
new external scratch root `R` prepared for the M22 and V9 releases
and the V12 paired build. Retain the mounted originals. Use one new
namespace per position. At the launcher revision run

```sh
family=development
panel="$P/ft25/pin_panel.py"
python3 -B "$panel" probe "$R" "$family"
python3 -B "$P/ft25/pin_smoke.py" "$R"
python3 -B "$panel" freeze "$R" "$family" > "$R/ft25/pin_$family.freeze"
python3 -B "$panel" check "$R" "$family" "$R/ft25/pin_$family.freeze"
```

Only after publishing the checked commitment, run the following at
its verified checkout. A different draw or clock requires a distinct
commitment. No replacement of an interrupted position. Verify closure
of all fourteen with no partial position before offline evaluation.

```sh
rev=$(git rev-parse HEAD)
marker="$P/evidence/ft25_pin_${family}_frozen.json"
python3 -B "$panel" run "$R" "$family" "$marker" "$rev"
python3 -B "$panel" boundary "$R" "$family" "$marker" "$rev"
python3 -B "$P/ft25/pin_results.py" "$R" "$family" "$marker" "$rev" > "$R/ft25/pin_$family.public"
```

The [private reader](pin_results.py) checks the original process and
request identities, replays the V9 independent truth and joins every
callback to the placement observations. The [public reader](pin_verify.py)
recomputes distribution, cost, proof coverage and the confirmation
trigger without a model. Original event and decision comparisons stay
in the previous readers. Public results include role and source digests,
aggregate exact amounts by currency, the registered masks and timing
observations. No executable, local identity, raw evidence or answer key
is included.

## V12 development commitment

[Commitment](../evidence/ft25_pin_development_frozen.json) SHA-256
`f9f22c4651258b20da900aa66b93fec8951a3b7480b8c0986489a2241bd1e3a4`.
The operator ran at
`6b3248c31d1127220c4ff01d3aaed4c8fac3ebbc`.
Use the subsequent commit containing this commitment as the trial
checkout. All 14 positions, 336 offers and 47 comparisons are bound
before exposure. Verify the published file against the independent
private copy and the pinned sources using `check` above. No results
were collected at registration. Only the original development inputs are eligible.
No earlier incomplete trial may contribute a result.

The release probe checked all 15 masks and returned SHA-256
`66728accd59ade222e6e386d3d51ee450082528311a9235215ffef864f87d59c`.
It observed restoration after 15 launches and 15 injected failures.
The isolated smoke check exercised the five V12 handshakes and the
original V9 handshake, rejected the unsupported three-copy launch
and left zero survivors. No inference. The 30 bound sources include
the observer and probe. Request, oracle, source, inventory and
population digests match the V9 development commitment.

## V12 development results

**No placement family qualified for fresh confirmation.** Use the
original serial path as the reference. The fastest placement, far0,
was 20.54% ahead of serial in pooled correct pairs per minute. Its
mirror was 4.56% behind. The first ambient visit also beat far0.
The test did not establish a transferable CPU placement or a cause
for the visit-to-visit variability. Do not pick a winning CPU number
after seeing the answers. Keep both faster and slower observations.

The [closed receipt](../evidence/ft25_pin_development.json) has SHA-256
`e2a94ccd4ef786e68612090cd0a574f113e9dd29bf6f30c0f2051ac4e1a20bc2`.
All fourteen positions closed without a partial or retry. The last
chain value before reveal was
`26b47729b6f57a9fe5e16957b29b9dd00eaa1ad2cfca5e56d13559ee9e497f1e`.
The operator, source and binary were
`6b3248c31d1127220c4ff01d3aaed4c8fac3ebbc`,
`f0557f4ccf3d0f6e6c0df5d6c7eec0dd009e1d1a` and
`1bf2b16b20d875155fd216cbea7f3458e5ba03f661074d845c9bf99ae7d1f8fa`.
The reference binaries remained M22 `4cc957b0` and V9 `95bf5ac6`.

### Correctness and exact amounts

All 336 offers returned in budget, representing the same 24 questions
in fourteen positions. Every comparison matched both role responses,
choices, probabilities, confidence, input tokens, routes, threshold
crossings and correctness. All 47 comparisons agreed with the
registered expectations for parity. All positions also matched the
earlier development role digests. The original count of transactions
is taken once. Scale two is unchanged.

| Currency | Originals | Exact minor units |
| --- | ---: | ---: |
| CNY | 16 | 4000000000000089068 |
| EUR | 15 | 4000000000000067035 |
| USD | 5 | 1000000000000022499 |

Per profile the two visits gave D1 36 correct, D3 28 and 28 jointly
correct out of 48 offers. Only 16 of 36 required abstentions were
jointly correct. D3 changed its choice on four reversals. D1 changed
none. At each original cut there were twelve source-consistent
proposals, zero incorrect proposals, twelve disagreements and eight
weak routes. At 0.75 there were fourteen abstain and two weak abstain
routes. At 0.9204599109258311 there were four abstain and twelve
weak abstain routes. These repeated development results do not erase
the [earlier errors on independent inputs](LANES.md#v9-separate-fresh-results--three-owners-per-wave).
No formal adoption, settlement, business verification or measured write.

### Complete costs

| Policy | Correct pairs/min forward / reverse | Pooled | Charged s | CPU s/correct pair | Peak tree / anonymous GiB | Verified P50 / P95 / max s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 3.313 / 3.265 | 3.289 | 510.852 | 65.115 | 4.491 / 1.063 | 40.180 / 64.047 / 70.300 |
| two | 3.125 / 3.631 | 3.359 | 500.168 | 44.209 | 7.136 / 1.326 | 40.469 / 70.165 / 89.152 |
| ambient | 3.893 / 2.833 | 3.279 | 512.275 | 45.777 | 7.136 / 1.326 | 38.344 / 72.591 / 81.735 |
| near0 | 3.613 / 4.135 | 3.856 | 435.666 | 39.752 | 7.139 / 1.326 | 35.022 / 60.114 / 66.993 |
| far0 | 3.794 / 4.150 | 3.964 | 423.811 | 39.091 | 7.136 / 1.325 | 34.541 / 57.041 / 63.425 |
| far1 | 3.149 / 3.128 | 3.139 | 535.243 | 52.320 | 7.136 / 1.326 | 44.238 / 68.388 / 68.902 |
| near1 | 3.119 / 3.146 | 3.132 | 536.345 | 52.358 | 7.143 / 1.326 | 43.430 / 68.658 / 69.567 |

The original two-copy strategy still reversed, losing 5.67% then
gaining 11.21% against serial. Its P95 increased 9.55%. With the
new checks and the same unrestricted placement, ambient gained 17.52%
then lost 13.23% against serial. Lower CPU use did not ensure lower
wall time. The largest tree RSS increase against serial was 59.05%.
Shared mapped pages may appear in more than one process. Each V12
arm kept at least 3,889 MiB above its reservation including the 2 GiB
guard. The entire collection cost 3,454.101 s. Rates also charge each
position for source preparation and independent readback. Total
charged CPU was 9,481.431 s.

### Timing and fairness

| Policy | Arrival to first native P50 / P95 s | First judge P50 / P95 s | Cold wave P50 / max s | Warm verified P50 / P95 s | D3 native P95 s | Overlap across owners s | Max overtaken |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 29.034 / 54.334 | 31.025 / 56.152 | 40.234 / 70.300 | 32.359 / 62.716 | 9.639 | 0 | 0 |
| two | 15.521 / 33.816 | 20.485 / 41.571 | 43.552 / 89.152 | 36.132 / 68.623 | 30.890 | 450.185 | 1 |
| ambient | 16.375 / 38.859 | 22.340 / 46.483 | 40.316 / 81.735 | 36.692 / 72.591 | 32.774 | 443.577 | 1 |
| near0 | 15.273 / 27.327 | 20.968 / 32.362 | 37.378 / 53.648 | 32.846 / 62.758 | 21.397 | 405.842 | 1 |
| far0 | 15.765 / 27.467 | 20.857 / 32.615 | 37.568 / 63.425 | 32.780 / 56.535 | 19.881 | 399.767 | 1 |
| far1 | 21.408 / 46.140 | 32.483 / 56.271 | 43.002 / 68.902 | 44.238 / 68.040 | 42.572 | 487.297 | 3 |
| near1 | 21.674 / 44.803 | 32.963 / 53.107 | 43.364 / 69.567 | 43.430 / 68.075 | 43.040 | 489.945 | 2 |

Serial internal queue P50 / P95 was 29.027 / 54.331 s. The other
controllers expose issue and native arrival offsets. Every profile
used 9,816 D1 and 19,728 D3 input tokens. First judges return zero
output tokens. No decoding rate, generative first text or cache benefit
is implied. Each serial visit launched two native workers, each
other visit three. The receipt separates worker verification and
load, measured native service, host checks, cleanup and readback.
No pressure event, timeout, surviving process or skipped owner.

The two far0 workers each served 24 D3 calls. With far1 the first
served 16 and the second 32. The largest native durations in that
pair were 46.134 and 17.791 s. The same imbalance appeared in near1
with maxima of 43.418 and 17.719 s. Even though the first D1 worker
kept CPU 4 throughout the fixed placements, its median native time
also rose from about 5.18 s in near0 and far0 to 8.52 s in their
mirrors. These observations cannot isolate physical topology from
time order, service variance and changing CPU contention. No fresh
draw was generated.

Across 40 worker groups the independent host checked 672 legs.
The controller recorded 30 attachment checks and 480 each at issue,
callback and delivery. The summed extra host mask checks took
326.505 ms, the longest 6.793 ms. All 2,142 observations matched.
The public `birth` and `host` entries in `effective.slots[].checks`
are bounded counts of observations, with no process birth value or
machine identifier. Both fields were checked at every occurrence
before publication.

### Recheck the development projection

Run from the dedicated checkout root with `P=research/cloud_ai_runtime`.
The verifier checks the published positions and the exact commitment
at collection revision `33691bf50276911264d1ccaa553a9609c521026f`.
No model, unpublished label or mounted worker is needed.

```sh
python3 -B "$P/ft25/pin_verify.py" "$P/evidence/ft25_pin_development.json" \
  e2a94ccd4ef786e68612090cd0a574f113e9dd29bf6f30c0f2051ac4e1a20bc2 \
  "$P/evidence/ft25_pin_development_frozen.json" \
  f9f22c4651258b20da900aa66b93fec8951a3b7480b8c0986489a2241bd1e3a4 \
  33691bf50276911264d1ccaa553a9609c521026f
```

The verified summary including newline hashes to
`2a5a33c0c817e0a7c50d3cd9b807bf4f8520fcaf0dfaeaadc3336ba39df294c8`.
