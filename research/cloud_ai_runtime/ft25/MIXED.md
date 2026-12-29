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
