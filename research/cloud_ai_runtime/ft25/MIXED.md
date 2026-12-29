# FT25 mixed workload protocol v3

Run **after** the registered, controller, affinity and vector trials in
[PLAN.md](PLAN.md). The two public diagnostics still run in the stock
registered application. No controller, extra CPU pinning, retrieval results
or new tools enter an investigation. This experiment tests whether the
M22 Rust foreground residency policy changes wall cost and pressure on a
constrained host with a competing 2+1 queue. The applications share the
CPU quota and physical RAM. They have separate loopback, processes, sessions
and stores. The two trees never run inference concurrently.

## Fixed interventions

Submit the unrelated foreground pair at the start of the first single
judge. Let the current grant finish. Before starting the paired lease, check
authority, lease release and resident identity, then unload the idle first
worker and confirm exit. Recheck the 4 GiB anonymous plus kernel memory
guard. Run the existing two-session M22 `live grounded 0` script, including
a real DSH tool call, one embedding lookup and a verified citation per
turn. This is the same synthetic task in each arm. Use M22
`45d5ddae4a68d3425ce01b1b5a3a8c856db098af` and its unchanged
`4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3`
release binary. The only intervention is `serial` versus `resident`
in that Rust supervisor. Validate each citation from the source in
readback. Foreground correctness must not steer the coordinator.

Release by a single-use ticket tied to arrival, request, case and observed
end of first-worker residency. Require the original case to remain active,
no leftover worker, a settled foreground process and no more than 480 s
from arrival, inclusive of queueing, with each foreground turn still limited
to 240 s. Expiry, cancellation or a stale ticket fails closed. The original
issuer handles the next independent lease, approval and decision timer.
No wait is inserted inside an existing grant. The original 1,800 s budget
and all existing stage and retry limits apply unchanged. Charge all waits
and reloads to case and trial wall time. Let the other case proceed without
an injected arrival. Record both orders. This design measures a cooperative
handoff between grants, without preemption of a live request.

## Locked order

Use a fresh output name per attempt. Never rerun over a failure.

```sh
for pair in serial_ab resident_ab resident_ba serial_ba
do
    mode=${pair%_*}
    if [ "${pair#*_}" = ab ]; then set -- window issuer
    else set -- issuer window
    fi
    python3 -B "$P/ft25/box_v3.py" "$R" "mix_$pair" "$mode" "$@"
    python3 -B "$P/ft25/summary_v3.py" "$R" "mix_$pair" > "$R/ft25/mix_$pair.json"
done
```

## Readback and limits

Join separate meters by launch, exit, release ticket and exact receipt
digests. Record wait for foreground, foreground time to first upstream
content per session, turn latency, source readback and terminal correctness,
worker starts, measured pressure, sum of CPU seconds, paired wait and both
case totals. The sum of sampled per-tree RSS maxima is a conservative
bound on the two sampled series, not a synchronized peak or an allocation
limit. Report pressure even without an OOM. Compare complete investigations
and gate dispositions separately, then compare ordered tool delivery,
requests and replies. Retain divergent paths. Four runs provide individual
observations only. Do not turn an unmeasured review into a correct decision
or combine reviews and foreground citations into a single correctness score.
Default remains the independent serial path. To roll back, discard both
isolated process trees and use v2 `registered` without foreground injection.

## Frozen observer failure and separate v3.1 readback

The first serial AB application and foreground both exited successfully
with zero surviving workers. The original `summary_v3.py` failed at its
procedure digest check with `NameError` on `hex_digest`. Its empty output
and first exception remain in private scratch. Rerunning that reader on
the same immutable capture produced the same error.

The [v3.1 observer](mixed_readback.py) verifies the original M28 file
`ba8661b12182323fd54e03d981c32b13bf73d89b649a4bd4f9a85e13f162b9c7`
before and after use. It runs the same read-only code in a fresh module
namespace with the omitted `readback_v1.hex_digest` import supplied.
[Tests](test_mixed_readback.py) check code equality and that no global
was installed in the original module. No worker, investigation, tool
handler or scorer changed. A second v3.1 read of serial AB produced
the same 70,569 bytes and SHA-256
`f1c59b01f4f6eff205850be299e926bce2c5fe6729cb46f8bfa8f55a6a3a21d6`.
The private observation contains local process identities. Do not publish it.

Keep the registered order and `box_v3.py` command. For every completed
capture run the following separate readback. Use a fresh output and
preserve failures, including an incomplete stream.

```sh
set -C
python3 -B "$P/ft25/mixed_readback.py" "$R" "mix_$pair" > "$R/ft25/mix_$pair.m31.json"
```

Issuer serial AB had six HTTP tool result deliveries, including one
refusal. The application counted five executed and forwarded evidence
reads. Preserve both counts. The final chat stream had a terminator
and mixed text and tool deltas. Its stage was `native_stream_rejected`.
V3 has no branch-specific parser observation.

## Readback after the frozen observer

The [mixed and placement reader](trial_public.py) first reruns the v3.1 or V4
observer on its local receipt and requires the same bytes. Use the checkout
root, M22 artifacts, the pinned public transport and a fresh output name
outside Git. A rejected observer cannot enter this path. Do not overwrite
a partial capture or restart an interrupted case.

```sh
python3 -B "$P/ft25/trial_public.py" "$R" "$name" > "$R/ft25/$name.public.json"
python3 -B "$P/ft25/trial_public.py" verify "$R/ft25/v1/transport.json" "$R/ft25/$name.public.json"
python3 -B "$P/ft25/prefix_times.py" "$R/ft25/$name.public.json"
```

To verify a published observation without the original machine, use
`verify` and substitute the published file in both read-only commands.
Compare the full SHA-256 with the publication. Only the original capture
has private worker identities and timing edges. The verifier checks the
version, recipe, model pins, application order, deployment references,
ordered tool delivery digest, original first-judge bytes, stage and
resource arithmetic, budget and terminal binding. The original observer
retains responsibility for private process checks. Each public file uses
its own synthetic ordering of workers and CLI processes. Do not join
workers across runs or across the two namespaces by number.

The [foreground reader](wave_public.py) uses the M22 session verifier
and the original source range. It checks a real embedding batch, one
tool request, its result in the next prompt and a final reply per turn.
The public receipt includes hashes, counts, timings, every rival's
position and exact citation checks. The first upstream frame is measured
from turn start, including lookup and reload. A tool delta can arrive
before text. The final answer request's first content time is relative
to that HTTP exchange. There is no measured client paint time here.
Never add the two first-frame timings to estimate it.

Each decision keeps its own original timer. The `between_arms_s` gap
belongs to full case time. The paired stage excludes it. Chat times
are measured HTTP intervals. Separately report internal native counters.
Tokenizer calls inside a tool are counted once. Time outside the recorded
edges is unassigned. CPU seconds are per process tree. Pressure counters
are cgroup-wide and may include ordinary file operations and small observer
tests in this workspace. No other model, compiler or download runs alongside
the mixed trial. No CPU mask changes after dispatch.

### Serial AB · first comparison position

The [public observation](../evidence/ft25_mix_serial_ab.json) has SHA-256
`e0d696a88801310202d6ae3d5c54e98681d3a00c44762c402da87290fb9db682`.
The capture checkout was `e279b27e3ba6130d26d71e36fc9c2cf3cbedd801`.
The observer also binds all registered review inputs at M28
`914880643fb1dcfe8786678d87a712ca79fc9f50` and the native foreground
at M22. No M27 dispatch controller was in this mixed review tree.
Both cases match the archived first seven paired POSTs. Both diverge
at POST eight. All six first-judge response byte strings match their
archived counterparts with zero output tokens.

| Case | Case s | Paired s | Chat requests | Result deliveries | Accepted reads | Final status |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| Window | 786.581 | 631.51 | 10 | 8 | 8 | Terminal matched, vote unmeasured |
| Issuer | 537.560 | 511.39 | 8 | 6 | 5 | Stream rejected, invalid investigation reply |

A refused result still has an argument digest, call digest, result
digest, turn and next request. Its HTTP delivery cannot be counted as
an accepted read. The ordered transport digest covers all six issuer
messages. It grants no business alias. Preserve the original counters
and the refused result. The observer does not guess which message was
refused from timing. Every submitted result and call digest must be
distinct for this publication profile. The first prepublication check
rejected the model role key in the new weights table. A mutation test
then exposed a missing check for duplicate result digests. The final
reader verifies both the call and result digests and reproduces the same
observation bytes. All 95 FT25 Python tests passed.

Window's final uncacheable request processed 4,806 tokens in 214.198 s,
generated 17 in 4.925 s and returned in 219.139 s. Issuer's last request
reused 6,145 tokens, processed 444 in 20.059 s and generated 269 in
86.293 s. It returned after 106.376 s with 1,288.908 s left. The 55,863
bytes contained 219 text and six tool deltas plus a terminator. Keep the
stream rejection separate from a timeout or missing terminator.

The foreground waited 8.062 s. Both sessions settled in 147.912 s
from arrival. Each used one tool and returned a correct original
citation. Turn times were 65.812 and 64.969 s. First upstream deltas
arrived at 40.073 and 39.217 s. Four foreground workers and seven
registered workers launched. The two sampled RSS maxima were
9,833,460 and 10,615,108 KiB respectively, at different points in time.
Both trees exited without survivors or OOMs. The combined CPU cost was
4,853.644 s across 1,369.228 s of trial wall time. No financial write
was measured. Keep the full task denominator.

### Bounded bodies in the registered series

Use [cut_trial.py](cut_trial.py) only after the original observer has
rejected the completed position as an incomplete stream. A successful
original read, a timeout or any other reader error makes this diagnostic
inapplicable. It rechecks the original source pins, grant clocks,
physical requests, both process trees in the mixed trial, deliveries
including refusals, worker births, wire bytes and exit meters. A
separate failure record is mandatory. Never overwrite the original
observer output. From the repository root with the original private
capture and immutable public archive, use a fresh output location.

```sh
set -eC
name=mix_resident_ab
python3 -B "$P/ft25/cut_trial.py" "$R" "$name" > "$R/ft25/$name.cut.json"
cmp "$R/ft25/$name.cut.json" "$P/evidence/ft25_${name}_cut.json"
python3 -B "$P/ft25/cut_trial.py" verify "$R/ft25/v1/transport.json" \
  "$P/evidence/ft25_${name}_cut.json"
```

The failure profile `ft25-cut-observation/1` carries the original
trial version, `frozen_observer=incomplete_stream` and
`eligible_for_speedup=false`. An incomplete native reply has a
`prefix_sha256`, no complete response SHA, and a null phase response.
It contributes no inferred token count, cache hit, parser call or
settled decision. All earlier exchanges and the failed request still
count. The observer checks a 131,073-byte diagnostic prefix, the fixed
131,072-byte cap, 200 chunked headers, absence of the terminator, and
the separate product stage and gate reason. When a placement trial
hits that limit, its Rust receipt must cover the prefix too. Its parser
trace must cover exactly the complete inputs. Any hidden or added
parser event fails verification.

### Resident AB · second comparison position

The [rejection receipt](../evidence/ft25_mix_resident_ab_cut.json)
has SHA-256
`c9d955761b1a312bab79b5c36473be3cb3be1128dd61f57a07f73747d826b511`.
The capture checkout was `593ed2b1009d2ccc1ba02519c80175523cc5c8f3`.
Measured review and foreground code are identical to the registered
M28 and M22 inputs. The M44 reader refused this position with
`incomplete stream`. Preserve that failure and its empty output.
The first additional vocabulary check rejected `case_db_query`.
It is a registered public name in this offer. The new failure reader
checks every delivery against the original offer. No grant was added.

| Case | Case s | Paired s | Chats | Result deliveries | Last observed s | Remaining s | Outcome |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Window | 744.368 | 592.69 | 9 | 7 | 179.993 | 1207.615 | Bounded prefix, input over budget |
| Issuer | 500.573 | 475.79 | 7 | 5 | 83.230 | 1324.648 | Complete mixed stream rejected |

Six of six no-output judges matched the original bytes. All 12 tool
results correspond to accepted reads. Window's ninth chat started its
first text at 9.848 s. There were 538 text deltas before the cap and
no terminator. The first eight chats processed 5,903 prompt tokens,
reused 24,200 and generated 350 with reported prefill and decode times
of 274.846 and 105.381 s. The prefix digest differs from the earlier
pinned window failure. Issuer's last chat reused 6,021 tokens, processed
447 in 20.602 s and generated 168 in 62.601 s. It ended with 117 text
and six tool deltas, 31,380 bytes and a terminator. Neither is a timeout
or a completed investigation. M28 cannot attribute a parser source line.

The foreground queue took 9.136 s. Both citations were correct with
six of six rank hits. It took 144.024 s from arrival through verification.
First upstream deltas took 45.206 and 22.617 s. Full turns took 73.715
and 51.783 s. Two foreground workers used 433.095 CPU s and peaked at
11,184,184 KiB sampled RSS. Seven review workers launched in the
separate tree with 31.203 s of total loading. The tree peaked at
10,696,208 KiB and used 4,169.023 CPU s. The arm took 1,273.761 s
wall time. The outer and foreground meters each saw 3,127 cgroup
memory maximum events over overlapping intervals. Do not sum them.
No OOM or survivor was observed.

Both AB arms match the first seven paired POSTs for each case,
including the same two early chat inputs. The full chat response
digests differ from the first exchange. Tool-call identities differ
from the first delivery. Even ignoring those IDs, the ordered
name, arguments and result digests diverge at the second delivery.
Final review inputs differ. Across foreground arms, embedding request
and response, ranks, first chat request and final answer agree on both
turns. The second chat request and history digest differ. The shorter
second turn came with higher foreground CPU and peak RSS here. No
end-to-end acceleration or adoption is established.

### Resident BA · third comparison position

The [public receipt](../evidence/ft25_mix_resident_ba.json) has
SHA-256 `663ed993b069935d52a733d673eb2c3372d547fd4b35c0e26778260d65d627e5`.
The capture checkout was `70c64d0863926bba6b823f86d1f8d1940d39e5d6`.
M28 and M22 measured source hashes agree with the previous arms.
The original six first-judge bodies match. The first seven paired
POSTs match each archive, with drift at eight. All 13 deliveries
were accepted reads. The M44 readback completed.

| Case | Case s | Paired s | Chats | Deliveries | Last observed s | Remaining s | Outcome |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Issuer | 591.525 | 450.40 | 7 | 5 | 68.807 | 1349.884 | Complete mixed stream rejected |
| Window | 657.119 | 644.64 | 10 | 8 | 232.870 | 1156.534 | Terminal matched, proof failed |

Issuer's last request reused 6,016 tokens, processed 440 in 19.462 s
and generated 161 in 49.326 s. The 29,691-byte response ended with a
terminator and included 110 text and six tool deltas. The original
reader rejected it. Window's last schema request offered no tools
and disabled prompt caching. Its first text appeared after 227.388 s.
The worker reported 4,805 uncached tokens in 227.372 s, 16 generated
in 5.480 s and no reuse. The 4,739-byte response and the terminal
record reconcile. The evidence gate still reports `proof_failed`.
Even this complete receipt offers no business score or adoption.

The foreground pair waited 10.592 s and settled 128.330 s from
arrival. Its first upstream deltas took 41.701 and 19.750 s. Full
turns took 65.543 and 43.124 s. Both citations and all six top ranks
matched. Two foreground workers used 367.445 CPU s and peaked at
11,406,612 KiB sampled RSS. Seven registered workers launched with
30.716 s of loading. The registered tree used 4,239.144 CPU s and
peaked at 10,685,820 KiB. Total trial wall time was 1,274.936 s.
Both meters observed 1,700 overlapping cgroup memory maximum events.
No OOM or survivor. Preserve order and case differences when comparing
against the last serial position.

### Serial BA and both registered orders

The [last receipt](../evidence/ft25_mix_serial_ba.json) has SHA-256
`4896ad5a8e4bb8df4936e256a183707aabe9073c6f6b5a2571875fccab0aa165`.
The capture checkout was `6181cea5f2e6462d7fb9567a2d4099518210cb78`.
All four positions used the same registered M28 code at
`914880643fb1dcfe8786678d87a712ca79fc9f50`, the same M22 executable
above and the same complete public inputs. Only foreground worker
residency varied within a direction. The registered review stayed
independent. Both process meters closed with zero survivors and no OOM.

| Case | Case s | Paired s | Chats | Deliveries | Last observed s | Remaining s | Outcome |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Issuer | 806.989 | 592.75 | 7 | 5 | 71.702 | 1207.704 | Complete mixed stream rejected |
| Window | 646.530 | 628.37 | 10 | 8 | 204.099 | 1172.837 | Terminal matched, vote unmeasured |

All 13 serial BA reads were delivered and forwarded. Issuer processed
440 new tokens in 25.090 s with 6,029 reused and generated 102 in
46.568 s on the last request. Its 16,565 bytes include 56 text and six
tool deltas and a terminator. The reader rejected the mixed stream.
Window's final request had 4,802 uncached prompt tokens in 199.066 s,
first text at 199.083 s and 17 generated tokens in 5.018 s. All 4,970
response bytes and the terminal record reconcile. The last paired tails
after the respective bodies were 0.488 and 1.233 s. The serial BA
registered tree used 4,688.738 CPU s, seven launches, 45.520 s of
loading and a sampled 10,524,380 KiB peak. Full launch to exit took
1,485.598 s including the foreground handoff.

### What changed with foreground residency

| Measurement, two orders per mode | Serial | Resident |
| --- | ---: | ---: |
| Correct grounded turns | 4/4 | 4/4 |
| Top ranks matched | 12/12 | 12/12 |
| Worker starts in foreground | 8 | 4 |
| First upstream delta per turn, P50 / max s | 40.073 / 59.828 | 22.617 / 45.206 |
| Full turn, P50 / max s | 65.812 / 91.927 | 51.783 / 73.715 |
| Both arrivals through foreground exit, total s | 347.368 | 272.354 |
| Correct turns per charged foreground minute | 0.69091 | 0.88121 |
| CPU s per correct foreground turn | 231.716 | 200.135 |
| Foreground sampled peak KiB | 9,836,028 | 11,406,612 |
| Shared cgroup maximum events counted once | 0 | 4,827 |
| Registered first responses identical | 12/12 | 12/12 |
| HTTP tool results / forwarded / refused | 27 / 26 / 1 | 25 / 25 / 0 |
| Complete investigations per offer | 2/4 | 1/4 |
| Paired investigations including failures, P50 / max s | 592.750 / 631.510 | 475.790 / 644.640 |
| Full experiment wall s including foreground | 2,854.826 | 2,548.697 |
| Full experiment CPU s | 10,058.701 | 9,208.708 |
| Complete investigations per experiment minute | 0.04203 | 0.02354 |

Nearest rank with four turns per mode. P95 is withheld for fewer than
20 observations. First delta is upstream, before a verified citation.
For the paired judges, serial versus resident D1 P50 was 5.767 versus
5.226 s, D3 14.384 versus 11.692 s. All judges emitted zero output tokens.
Across the two foreground pairs each mode processed 2,956 chat prompt
tokens, reused zero, generated 180 and embedded 576. The matched
embedding requests, responses, rankings and cited answers agree in
both directions. First chat requests agree but their response bytes
differ. Second chat requests and history digests differ.

| Charged foreground time, seconds across both orders | Serial | Resident |
| --- | ---: | ---: |
| External queue | 20.267 | 19.729 |
| Rust queue | 0.00165 | 0.00222 |
| Verification | 28.385 | 14.962 |
| Loading | 74.299 | 26.307 |
| Preflight | 0.208 | 0.181 |
| Native calls | 204.020 | 191.606 |
| Other time inside turns | 1.815 | 1.107 |
| Setup, verification and exit outside turns | 18.373 | 18.460 |

The foreground sum fell 21.6% here. Avoided verification and loading
account for 61.414 s of the 75.015 s difference. The result is
order-sensitive. Arrival to settlement changed from 147.912 to
144.024 s in AB, with higher CPU time and slower first turn, and
from 199.456 to 128.330 s in BA. First deltas in BA were 59.828 and
53.171 s for serial versus 41.701 and 19.750 s for resident. The
foreground peak increased 16.0%. Both meters see the same pressure
counter. Their peaks occurred in separate trees and cannot establish
a simultaneous maximum.

All matched registered comparisons shared seven initial POSTs, including
two chat inputs. Chat response bytes and tool call identities differed
from their first exchange. Ignoring call IDs, only the first ordered
name, arguments and result agreed. None of the four final review inputs
matched across modes. Even the common two issuer inputs (4,764 new
tokens in total) varied from 268.781 s serial to 181.717 s resident
prefill in BA despite unchanged review code. The resident AB cut
stays in the denominator. No new 1,800 s timeout occurred. No measured
financial write, verified decision or cost per settlement is available.
Keep serial as the fallback. These foreground observations do not
qualify residency as a general improvement.

### Public comparison

With the pinned public transport in `$R/ft25/v1/transport.json`, run
from the checkout root. The reader checks all four pinned archives
and both order assignments, including the rejected prefix. It preserves
the difference between an unknown reply and a complete unequal reply.

```sh
python3 -B "$P/ft25/test_paired_trials.py"
python3 -B "$P/ft25/paired_trials.py" "$R/ft25/v1/transport.json" "$P/evidence" mixed | sha256sum
```

The printed report hashes to
`9328642aeefa25ff9232f801c10a7b97b9594d305babea6a69ba30917fdf8b39`.
See [paired_trials.py](paired_trials.py) for exact per-offer timings,
ordered deliveries, request and response comparisons, launch, worker
continuity and failure accounting. The two existing observers remain
unchanged.
