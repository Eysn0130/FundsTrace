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

## Spread AB · second position

The [public observation](../evidence/ft25_topo_spread_ab.json)
has SHA-256 `83d948768ea0fb7736655ce909c5253a53a9ebfaeaacd1be46e7ce436155785e`.
The capture checkout was `ad7782611e8e934cb5e2385852a095fbdb557bc7`.
The M43 launcher applied CPU set 0, 1, 2, 4 before any worker input.
M44 probe and M27 reference controller matched. Two starts each of
D1, D3 and Qwen. All six first responses matched their archive, with
zero generated tokens. Every delivered tool result was forwarded.

| Case | Case s | Paired s | Chats | Delivered reads | Final HTTP s | Budget left s | Disposition |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Window | 607.391 | 592.26 | 10 | 8 | 200.944 | 1,209.145 | Terminal matched, review vote unmeasured |
| Issuer | 522.839 | 500.69 | 7 | 5 | 94.273 | 1,299.715 | Non-submission mixed reply rejected |

Window's uncached final prefill accounted for 196.127 s on 4,821
new tokens. First text took 196.140 s. The worker generated 17 tokens
in 4.804 s. The 4,971-byte reply took 272,006 ns to parse. All ten
reads returned in 3.228 ms combined. The paired tail lasted 1.428 s
and post-lease readback 0.030 s. A terminal match does not verify
the review outcome.

Issuer reused 6,027 prompt tokens, processed 447 in 20.559 s, then
generated 219 in 73.693 s. First text took 20.579 s. The complete
44,063-byte response included 170 text and six tool deltas, a tool
finish and a terminator. After six native returns, the final reader
raised `TerminalFailure` at line 721 in 1,797,433 ns. The combined
parser time was 3.662 ms. Paired tail was 0.426 s and post-lease
readback 0.032 s. Neither case had a gateway-generated close.

For each case, both AB layouts shared seven initial paired POSTs.
That includes two chat inputs. Packed and spread prefill on these
inputs took 113.719 and 110.954 s on window, 200.833 and 196.153 s
on issuer. Raw chat response hashes already differed on the first
exchange. The first result agreed by tool name, arguments and
result bytes, with a different call identity. The second differed
even without the call identity. Final requests and replies differed.
The shorter common prefill did not translate into shorter end-to-end
times on either case in this order.

Launcher wall time was 1,161.258 s, CPU cost 4,175.686 s, peak
sampled tree RSS 10,745,300 KiB and total loading 40.106 s. No
memory maximum event, OOM or survivor. Use `name=topo_spread_ab`
for the cost reader. Its output SHA-256 including the newline is
`912a5da9a0fb8d85d1041da496e2a11a6e4e569785916ed380008a56b1c42fb3`.

## Spread BA · third position

The [rejection receipt](../evidence/ft25_topo_spread_ba_cut.json)
has SHA-256 `43cc82caec6db5e0ba37132bed8dd48ef433ac64f07bfb3fb64295d1d629732d`.
Capture checkout `62ee6a128aaa22ef119694981fad16413af6150f`.
The M43 launcher, M44 probe, M27 controller and mask 0, 1, 2, 4
matched. Six workers, two per role, all first-judge bytes equal.
All twelve delivered results were forwarded. No local closing
serialization, complete investigation, passing gate or adoption.

| Case | Case s | Paired s | Chats | Delivered reads | Final observed HTTP s | Budget left s | Disposition |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Issuer | 484.837 | 461.40 | 7 | 5 | 52.974 | 1,339.275 | Non-submission mixed reply rejected |
| Window | 614.806 | 601.50 | 9 | 7 | 191.219 | 1,199.092 | Incomplete bounded prefix |

Issuer reused 6,018 tokens and processed 448 in 22.314 s. First text
took 22.337 s. The worker generated 97 tokens in 30.639 s. The final
15,348-byte body included 51 text and six tool deltas with a tool
finish and a terminator. After six returns, the reader raised
`TerminalFailure` at line 721 in 758,570 ns. Total measured parsing
was 3.135 ms. Paired tail 0.723 s and post-lease readback 0.038 s.

Window's first eight native calls had 5,905 new prompt tokens, 24,216
reused and 361 generated. Their total prefill and decode took 259.038
and 110.626 s. Eight native parsers returned in 3.510 ms combined.
First text on call nine arrived after 10.740 s. The observer saw 540
text deltas and 131,073 bytes at the 131,072-byte limit. No terminal
frame, complete body digest, native counters or ninth parser call is
established. The prefix has SHA-256
`7a0c47b0e3a46b7525424d21ea9e938519e10653a0eb9d84518e871923d72ce4`.
Keep the runtime stage `native_response_over_budget` separate from
the review reason `input_over_budget`. This is not evidence of a
shortened input. The paired tail was 0.621 s and post-lease readback
0.028 s. No inference about missing text or its cost is warranted.

The namespace exited cleanly without survivors, OOMs or memory
maximum events. Launcher wall 1,127.947 s, CPU 4,049.637 s, peak
sampled tree RSS 10,848,552 KiB and model load 40.662 s. Lightweight
checks including a 7.098 s Python suite overlapped this position.
The original observer then exited with `incomplete stream`. It
produced no successful report. Retain that error, use the separate
failure-only reader and resume with the fourth position only.

```sh
name=topo_spread_ba
python3 -B "$P/ft25/cut_trial.py" "$R" "$name" | cmp - "$P/evidence/ft25_${name}_cut.json"
python3 -B "$P/ft25/cut_trial.py" verify "$R/ft25/v1/transport.json" "$P/evidence/ft25_${name}_cut.json"
python3 -B "$P/ft25/reader_cost.py" "$R/ft25/v1/transport.json" "$P/evidence" "$name" | sha256sum
python3 -B "$P/ft25/test_observed_cuts.py"
```

Cost readback SHA-256 including newline
`6daad855b50a91d2e61f7537b50655e71241c7961b51bc4baa22814bc0af5747`.
The [measured checks](test_observed_cuts.py) keep three distinct
window prefixes and final requests for the same public input. The
original negative test selected an unrelated array position in the
case-grouped parser records. Selecting by case and sequence now
tests the intended mutation. All 24 focused checks passed. No
capture, original reader, limit or classification was changed.

## Packed BA · fourth position

[Failure-only receipt](../evidence/ft25_topo_packed_ba_cut.json)
SHA-256 `52b3604b23d1cdd849d31b23530669d1af82184b8adb9f2bd89ab8b1df59096a`.
Capture checkout `5a69cf65167307d1fe8c9af0cae1be94eaae2daf`.
After the third position's reader failed, only the outstanding
fourth position ran. All six worker launches used the original M27
controller, M43 launcher and packed mask 0, 1, 2, 3. Six first
responses matched, twelve tool results were forwarded. There was
no local close, complete investigation, verified review or write.

| Case | Case s | Paired s | Chats | Delivered reads | Final observed HTTP s | Budget left s | Disposition |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Issuer | 504.640 | 479.90 | 7 | 5 | 61.673 | 1,320.517 | Mixed reply with a non-submission tool |
| Window | 609.267 | 595.63 | 9 | 7 | 203.356 | 1,204.857 | Incomplete bounded prefix |

Issuer's worker reused 6,030 tokens and processed 442 in 20.713 s.
First text took 20.740 s. Decode took 40.940 s for 128 tokens.
The complete 22,604-byte reply contained 81 text and six tool deltas.
The last parser raised `TerminalFailure` at line 721 in 991,879 ns.
Combined parse time was 4.651 ms. Paired tail 0.449 s and post-lease
readback 0.031 s.

Window's eight complete calls used 5,482 new tokens, 23,827 reused
and 362 generated. Prefill took 232.199 s and decode took 120.629 s.
Eight parsers returned in 2.893 ms combined. First text in call nine
took 13.881 s. The 539 text deltas observed before the fixed guard
do not establish the number of generated tokens. No terminator, final
worker timings or ninth parser were observed. The 131,073-byte prefix
at the 131,072-byte cap has SHA-256
`48b32dcb4dccef843f8c207a8fd51ab32e509cd43ec909fcd3915fd24cd5c96e`.
Keep stage `native_response_over_budget` and reason `input_over_budget`.
Paired tail 0.506 s and post-lease readback 0.025 s.

Launcher wall 1,138.571 s, CPU 4,119.284 s, peak sampled tree RSS
10,707,788 KiB, worker load 42.609 s. No survivors, OOM kills or
memory maximum events. Lightweight development and synthetic checks
overlapped collection. The original observer exited with
`incomplete stream` and no successful report. Use the separate reader
below. Do not repeat or substitute either attempt.

## Placement decision

| Both orders, four offers per layout | Packed | Spread |
| --- | ---: | ---: |
| Complete investigations | 1 | 1 |
| Issuer parse exceptions / window cuts | 2 / 1 | 2 / 1 |
| Native HTTP timeouts / first drifts | 0 / 0 | 0 / 0 |
| First single D1 P50 ms | 4,762.160 | 4,824.052 |
| First paired D1 / D3 P50 ms | 4,627.301 / 12,076.147 | 4,303.450 / 11,397.435 |
| Paired elapsed P50 / max s, all attempts | 479.90 / 595.63 | 500.69 / 601.50 |
| Wall / namespace CPU s | 2,271.587 / 8,167.866 | 2,289.205 / 8,225.323 |
| Worker launches / load s | 12 / 85.786 | 12 / 80.769 |
| Peak sampled review tree KiB | 10,739,848 | 10,848,552 |
| Successful reads / delivered results | 25 / 25 | 25 / 25 |
| Completed investigations per wall minute | 0.02641 | 0.02621 |

Nearest-rank P50 includes failures. P95 and cost per correct settlement
remain unavailable. Neither layout has a recorded adoption. Financial
writes were unmeasured. The two AB window terminals have different
dispositions. In BA both bounded prefixes are incomplete. In all four
layout comparisons, the first seven POSTs including two chat requests
match, yet response digests already differ on the first chat. The first
tool result matches by name, arguments and result without its local
call ID. Do not pair later work by input label alone.

BA common chat requests used no cached tokens. Packed and spread
prefill took 200.161 and 198.694 s on issuer (4,764 new tokens),
109.072 and 115.190 s on window (2,782 new tokens). Each pair generated
35 tokens per layout. Decode took 10.092 and 9.761 s on issuer,
9.615 and 9.715 s on window. These small changes and different
later workloads do not justify a placement default. Keep the original
control and reject interrupted responses.

```sh
name=topo_packed_ba
python3 -B "$P/ft25/cut_trial.py" "$R" "$name" | cmp - "$P/evidence/ft25_${name}_cut.json"
python3 -B "$P/ft25/cut_trial.py" verify "$R/ft25/v1/transport.json" "$P/evidence/ft25_${name}_cut.json"
python3 -B "$P/ft25/reader_cost.py" "$R/ft25/v1/transport.json" "$P/evidence" "$name" | sha256sum
python3 -B "$P/ft25/paired_trials.py" "$R/ft25/v1/transport.json" "$P/evidence" topology | sha256sum
python3 -B "$P/ft25/test_closed_placement.py"
```

Final position cost SHA-256
`440ad142c6327981712ddefae7472365e592baa590a33569bb5beb4ffe5cc48a`.
The four-position comparison including newline has SHA-256
`ce084dbf6e2bf869d6e254405783001949a93ae8076554580e71bcc917045449`.
The earlier mixed comparison digest is unchanged. All 28 focused
controls passed. [Four new checks](test_closed_placement.py) include
an explicit comparison of four equal-sized window prefixes with four
different requests and four different prefix digests.
