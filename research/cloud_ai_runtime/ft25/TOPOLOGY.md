# Equal-width CPU placement follow-up

This is a new experiment, after v2 and the mixed trials. The v2 profile
narrows only a new Qwen worker to the first four CPUs. The placement
executable in [placement](placement) sets a mask on a child **before**
the issuer and any model worker start. It leaves the launcher’s parent
process and the rest of the machine unchanged. Both arms use the M27
Rust reference controller. Keep v2 results and this comparison separate.

## Hypothesis and controls

This VM reports five allowed logical CPUs and a four-vCPU cgroup quota
on a single NUMA node. Linux reports shared L2 lists `0-1`, `2-3`, `4`
in the sysfs index2 cache records. Physical host cores are unknown. Compare four
eligible CPUs from two reported L2 groups with four from three. Use
the initial mask at process creation only. Broader distribution might help
prefill or reduce contention. Equal thread count, slot count, context,
controller, evidence, clocks, tool budget and model serving arguments are
required throughout. No speed or cache assumption is used in admission.

| Order | Rust policy | Allowed CPUs | Diagnostic order |
|---:|---|---|---|
| 1 | packed | 0,1,2,3 | window, issuer |
| 2 | spread | 0,1,2,4 | window, issuer |
| 3 | spread | 0,1,2,4 | issuer, window |
| 4 | packed | 0,1,2,3 | issuer, window |

Use exact user-space and kernel receipts. The launcher validates the
controller and issuer bytes twice, checks live memory and quota, parses
mutually consistent CPU membership and tests the mask in a separate child.
The v2 controller checks the actual worker's effective affinity, birth,
listener, executable and arguments around requests. Reconcile these against
the v4 readback's exact policy, the issuer observation, each dispatch and
response, grants, revocations and wire data. Report any drift. The v4 proof
has its own fixed expected masks. The two profiles use different
machine layouts and require separate reports. Keep the controls, failures
and denominators even when answers or tool paths differ.

The same read-only observer on both arms records where the original
chat stream reader returns or raises. Save only a response digest, bound
source line, class and duration. Record the gateway's own closing
serialization separately by digest and duration. It has no native turn,
model tokens or first-token credit. Match any terminal's actual writer
and ordered investigation requests after the blind turn. Re-raise the
identical exception or return the identical object. Do not parse a second
time, retain prose, transform a mixed reply, resubmit an action or create a grant. The
[source](../../../app/services/official_review_wire.py#L714) and
[gateway](../../../app/services/official_review_gateway.py#L444) still
decide what happens next. Protocol unit tests can establish reader behavior
but cannot retrospectively locate the branch in an earlier run.

## Verification and stop conditions

```sh
export CARGO_TARGET_DIR="$R/ft25/placement-target" CARGO_BUILD_JOBS=1
m="$P/ft25/placement/Cargo.toml"
cargo test --offline --locked --release --manifest-path "$m"
cargo clippy --offline --locked --release --manifest-path "$m" --all-targets -- -D warnings
cargo build --offline --locked --release --manifest-path "$m"
"$R/ft25/venv/bin/python" -B -m unittest discover -s "$P/ft25"
python3 -B "$P/ft25/topology.py" "$R" probe
```

Use Rust 1.91.1, x86-64 Linux, release defaults and the local lockfile.
Before dispatch, publish `evidence/ft25_placement.json`. It binds the child
CPU lists, launcher identity, observer revisions, controller, worker policy,
wire reader and gateway. Preserve all four positions in this order. When
reproducing with a different binary hash, make a new commitment. Never
rewrite the existing one. The authorized Linux setup must be available.

```sh
set -eC
set -o pipefail
for pair in packed_ab spread_ab spread_ba packed_ba
do
  name=topo_$pair
  python3 -B "$P/ft25/topology.py" "$R" probe | cmp - "$P/evidence/ft25_placement.json"
  "$CARGO_TARGET_DIR/release/ft25-placement" "${pair%_*}" "${pair#*_}" "$R" > "$R/ft25/$name.placement"
  python3 -B "$P/ft25/topology.py" "$R" "$name" > "$R/ft25/$name.json"
done
```

The CPU-stat differences include other cgroup activity. Use per-namespace
CPU seconds for task cost. Report independent review wall time, synthetic worker aliases
and reloads, first-judge latency and byte equality, terminal completion,
tool delivery order and first divergence, uncached prefill and decode
separately, rejected replies and pressure. Do not estimate a population
P95 from two repetitions. Keep shorter failed attempts in the failure denominator.
Any interrupted, over-budget, unauthorized or failed observation is
unusable. Submit no write. To roll back, discard the trial and use the
stock registered control. Do not switch placement after a first input.

## Checks before collection

The initial local probe verified both mask choices with launcher
`662d25ba8009f1d3b83e1806e43fae5c0eb9b0663b1e525c4b4bbab1c07d51fd`.
A new synthetic control then added coverage for a locally
generated closing stream after a submission. A first negative test exposed
a Python type issue. An exit value of false compared equal to integer zero.
The observer now checks the types, exact quota and both child masks. It
refuses a changed closing origin, unmatched body, reordered response,
duplicate reader or extra CPU. The frozen M27 worker and original readers
are unchanged. Five placement tests, formatting, Clippy and the 83-test
FT25 suite passed before collection. These controls have no economic
interpretation. An attempted probe refresh during the mixed trial was
refused for contention risk before execution. Recheck the same launcher
and freeze the final observer hashes after that workload exits and before
any placement trial.

## Frozen child probes

[Commitment](../evidence/ft25_placement.json) SHA-256
`7d8676ada7217ba0d123ae68bb4095d1ece530b4c80a0673b941e5120b78c26c`.
M43 source `593ed2b1009d2ccc1ba02519c80175523cc5c8f3`. After the first
mixed runner exited, both process meters showed zero survivors. No model
or controller was running. Two isolated probe invocations then agreed byte
for byte. The original pre-observer mask and child executable checks
also matched. Only the two observer source hashes changed. Repeat the
exact probe comparison above before each dispatch. Run all remaining
mixed arms first.

## Separating response production from parsing

The additional [cost reader](reader_cost.py) consumes only the public
V4 receipts committed to [paired_trials.py](paired_trials.py). It
rechecks the original reader and gateway source hashes. For each
completed native POST it joins the case, sequence, response digest,
reader result and duration. A local gateway serialization is a separate
event. It cannot increase the model call count, token total or reuse.
An observed prefix has no complete native response, parser duration
or server counters. The two HTTP timing measurements use different
endpoints in the [observer](clock_v1.py). Both remain explicit.

| Observed reader site | Interpretation restricted to the pinned source |
| --- | --- |
| Return without an exception site | The reader returned. A matching terminal, proof and business verification each require their own evidence. |
| TerminalFailure at 721 | Text plus a non-submission tool. The rejection precedes a tool result. No tool identity can be recovered from this line alone. |
| MixedSubmission at 720 | Text plus a submission. A later tool-free request needs its own dispatch receipt. |
| TerminalFailure at 705 or 709 | Rejected finish signal or missing finish or terminator, respectively. |
| Other exception | Preserve its original class and site. Do not infer a cause. |
| No parser on the confirmed bounded prefix | The byte cap stopped collection upstream of the reader. No inferred complete body or decoding duration. |

The observed server prefill and decode counters are inside the HTTP
interval. The difference is unassigned. It does not time a queue,
a parser or a particular CPU operation. The paired tail runs from
the last body observation through exit from that arm and can include
the parser. Never add these overlapping times. No branch in an earlier
capture can be located retroactively with this tool.

```sh
python3 -B "$P/ft25/test_reader_cost.py"
python3 -B "$P/ft25/reader_cost.py" "$R/ft25/v1/transport.json" "$P/evidence" "$name"
```

Five synthetic controls passed. They cover changed identities, type
confusion, a bounded prefix, an unrelated exception and the separate
timing endpoints. A missing or unpublished arm must fail.

## Packed AB · first position

The [public observation](../evidence/ft25_topo_packed_ab.json)
has SHA-256 `c3badddd01fdf1cf28822df259c5377efad2d8963594f593decdb62177bb16b3`.
The capture checkout was `b48080a7fb67517d2f6bbc12c2b4beb52a5cdac0`.
M43 source, M44 probe and M27 reference controller matched. All six
worker launches used the approved CPU set 0, 1, 2, 3. D1 remained live
from single to paired in each case. All six first responses matched the
public archive, with no output tokens. The first seven paired POSTs
matched each historical request sequence. Later inputs diverged.

| Case | Case s | Paired s | Chats | Delivered reads | Final HTTP s | Budget left s | Disposition |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Window | 597.719 | 580.99 | 10 | 8 | 193.188 | 1,220.295 | Terminal matched, proof failed |
| Issuer | 501.850 | 478.00 | 7 | 5 | 58.749 | 1,322.400 | Non-submission mixed reply rejected |

All 13 delivered reads were forwarded. No gateway-generated closing
stream occurred. In window, all ten native reads returned in 4.240 ms
combined. The last 4,013-byte reply had no prompt reuse. Its 4,804
new tokens took 189.666 s, first text appeared at 189.678 s and 13
generated tokens took 3.509 s. The parser returned in 0.398 ms.
The paired tail was 1.314 s and post-lease readback 0.028 s.
The terminal record supplies no verified business result.

Issuer had six native returns before the final reader raised
`TerminalFailure` at [line 721](../../../app/services/official_review_wire.py#L721)
in 988,258 ns. Total parser time was 4.554 ms. The complete 20,930-byte
response included 74 text and six tool deltas, a tool finish and a
terminator. The measured branch requires nonblank text together with
a non-submission tool. It does not identify a tool or authorize a retry.
The worker reused 6,003 tokens, processed 447 in 21.060 s and generated
121 in 37.665 s. First text appeared at 21.083 s. The paired tail
was 0.433 s and post-lease readback 0.036 s. No other execution may
borrow this source location or classification.

Launcher wall time was 1,132.671 s. The namespace used 4,048.582 CPU s
and peaked at 10,739,848 KiB sampled RSS. Model loading took 43.177 s.
No memory maximum event, OOM or survivor was observed. This first
position alone gives no comparison or speed recommendation.

For the commands above use `name=topo_packed_ab`. The cost reader
output, including its final newline, hashes to
`9c80813a171e1a1e411f21a9a6a522a1bf73eab9549693cb35d5114f9d7053bc`.
Four [public controls](test_placement_receipt.py) check event order,
identity, measured source sites and independence of proof from parsing.
