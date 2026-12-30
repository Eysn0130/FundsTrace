# V7 · CPU admission under a full indexing queue

This separate synthetic experiment follows V6. It does not run inside
an earlier trial. The target is a specific boundary in the existing
[scheduler](../src/scheduler.rs). The global 128-job limit is checked
on admission. Foreground priority applies only after admission.
A successful lookup sets the [20-second quiet period](../src/main.rs)
for background work. During it a producer can fill all available places
before a later lookup reaches the scheduler. Test whether bounding
outstanding submissions at that producer preserves foreground service
without dropping work, silently extending a deadline or changing order
within a session. A failure response is never retried.

## Locked control and workload

Use the same M22 serial Rust supervisor and full embedding batch on
both paths. The source revision is
`45d5ddae4a68d3425ce01b1b5a3a8c856db098af` and the binary is
`4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3`.
Use one thread group of four CPU threads, b12548, one 8K embedding
slot and the 0.6B Q8_0 file. Verify pins and actual launches. Use
separate offline namespaces and fresh processes. No GPU, outside
network, prior history, corpus change, result reuse, worker retuning
or new cache. Inputs are repeated synthetic probes of existing source
and question bytes in independent scopes. These are not distinct
business cases. Nothing is indexed persistently or promoted.

The [earlier two receipts](../evidence/mixed20.json) have SHA-256
`f299ae50a145b07cfe014844da09f2ba819a5ccb426726522d500fee8a6923f9`.
All twelve earlier embedding calls agree on the 636-byte request
`b263ef96a54795c1b5622ad41b199d9c48c2a6ecc2aa0a3971609ddc5649c58b`,
the full response, normalized vector bytes, ordered rival lists and
token counts. Compare those digests independently after each attempt.
Keep [the expectations](test_intake_spec.py) outside the worker and
the submission controller. The three queries address three different
originals. Require the correct source first in each complete list.
A failed batch earns no successful lookup or index credit.

```sh
python3 -B "$P/ft25/test_intake_spec.py"
python3 -B "$P/ft25/intake_spec.py" | sha256sum
```

Three pre-collection tests pass. The [schedule](intake_spec.py)
prints a commitment with SHA-256 including newline
`b7a8e1142ef0b7d2397ccd95b2b3dd02a9f034f111dcd7aa3cba0f6dbc8ddea6`.
It contains no expected answer. The four positions are eager AB,
window AB, window BA and eager BA. Here window refers to the
outstanding index count. These are unrelated to the review fixtures.
Do not run until the implementation and build identities are also fixed.

## Issuance and outcome rules

In each position, bind 13 disjoint synthetic owners. Issue one cold
foreground lookup. On return, present a burst of 128 index batches
across eight sessions and four independent foreground lookup batches.
Assign the same burst arrival time to all 132 requests before any
submission. AB lists the eight owners once per round, 16 times, then
the four foreground owners. BA reverses each list. Keep logical
tickets separate from monotonically assigned physical submission IDs.
Never let a newer ticket in the same scope overtake an earlier one.

* Eager forwards all 128 background requests and then the four
  foreground requests. A full queue can produce a terminal busy
  refusal. Do not delay or resubmit a refused request.
* Window allows one in-flight index batch per owner. Forward one
  round, then the four foreground requests. Only the original owner,
  binding and completed ticket may release the next index batch.
  The remaining tickets belong to the source producer. Count every
  held request and its time before dispatch.

Use one admission controller in both positions. Keep the original
240 s lookup and 600 s index limits, including time waiting outside
the supervisor and verified readback. Preserve the 20 s quiet period,
work quotas, maximum jobs and memory limits. The 132 payloads would
total 83,952 bytes. No speculative model dispatch, reclassification,
batch splitting, extra grant or external input. Recheck on release
and delivery. Refuse changed, stale, duplicate and late work.
Keep any missing, failed or interrupted position and do not replace it.

Report all 133 offers per position, separating the first cold
lookup. Compare foreground successes under saturation, busy replies,
timeouts, index completion and fairness by equally backlogged owner.
Measure how many other index jobs pass a waiting owner. Require
that both directions keep all previously correct outputs, order,
complete evidence and resource limits. Report time waiting at the
source and in the supervisor alongside end-to-end, native, startup,
CPU, memory and release costs. Include the cost of rejected work and
all quiet periods. Use wall and CPU cost per correct completed batch.
Show individual cold and foreground times, P50 and maximum for small
groups, and nearest-rank P95 only for groups with at least 20 offers.
A shorter rejected path earns no latency advantage. Do not infer a
general load distribution from a deliberately saturated queue.
Any new loss, displacement, contamination or changed vector precludes
a recommendation. Rollback uses the original M22 producer and unchanged
scheduler.

## Producer implementation

The separate [Rust crate](intake/src/lib.rs) retains offer metadata
and no model output. Its [host pipe](intake/src/main.rs) shares
the existing M53 process verifier. It checks the live M22 supervisor,
adapter and embedding worker before admitting a burst and at every
result. A fresh binding covers purpose, complete original scope,
source, ordered request digest, role, arrival, serving contract,
worker, weights, supervisor, controller and boot. The host remains
responsible for original authorization, literal input bytes, checking
native vectors and applying withdrawal to any in-flight worker.

The first dispatch list differs between modes. Deferred work can
move only from its owner's FIFO when the matching physical and
logical job returns. A reply from a withdrawn generation, a replayed
challenge, a busy refusal with waiting siblings or a late callback
cannot release that capacity. Withdrawal returns both submitted
physical IDs and deferred tickets to the host. The same monotonic
origin applies to all burst deadlines. Reject an incomplete account
on close. A returned response digest indicates transport only.

The [lockfile](intake/Cargo.lock) differs from the M53 lock only by
one local package. SHA-256
`ea84ca4368713806cc86c598608dd4e249465e2bc86dbca52e9ef70a606e2a01`.
Offline dependency resolution and formatting passed. Seven
[synthetic Rust controls](intake/src/tests.rs) are part of this
source checkpoint. Compilation, validation against a real supervisor
and the outcomes of the four positions are pending. Keep both
existing dependency crates and their measured targets unchanged.

### Isolated host

The [launcher](intake_box.py) supplies a read-only request and
ordered descriptors. It mounts the pinned supervisor, new controller,
one model, verified runtime assets and the six specified Python
modules in a fresh network and process namespace. No oracle, previous
result or source generator enters the capsule. The trusted
[host](intake_live.py) binds all sessions and checks the first live
worker before presenting the common burst. Readback checks raw
response identity and every row, count, index and norm. It compares
the full rankings computed by normalized dot product, cosine
similarity and normalized Euclidean distance. The output is private.

The host assigns physical IDs at actual submission. It checks
challenge, scope, request, current clock and remaining milliseconds
then waits under the earliest outstanding deadline. A busy reply
must contain only the physical ID and explicit status. No model
bytes can be attributed to that refusal. Total arrival-to-finish
includes intake, verification and readback. Queue and worker clocks
are nested. Hold for import, release all 13 bindings and require
a clean exit after the last ticket.

Six [host checks](test_intake_host.py) and the original three schedule
tests passed. The Rust binary, independent public projection and real
comparison are still pending. After the build identities are committed
and all earlier campaigns have closed, use the following sequence once.
Keep the checkout unchanged across the four positions.

```sh
python3 -B "$P/ft25/test_intake_host.py"
for name in eager_ab window_ab window_ba eager_ba
do
  python3 -B "$P/ft25/intake_box.py" "$R" "$name" "$approved" || break
done
```

## Reproducing the intake controller

The [isolated builder](intake_build.py) validates the complete
[M69 lookup closure](../evidence/ft25_batch_build.json) including the
shared process observer. V7 adds five pinned inputs from
`d1da9c4c51f65902b0e00567db9ec4c484190e49`. Its lock SHA-256 is
`ea84ca4368713806cc86c598608dd4e249465e2bc86dbca52e9ef70a606e2a01`.
Removing the local intake package leaves the ordered M53 package
records identical. All 24 external archive hashes must match.

Use the same M57 offline release environment, compiler and normalized
paths recorded in [the build procedure](../DSH_RUNTIME.md#clean-offline-builds-for-the-separate-lookup-and-device-experiments).
This driver makes no change to the original kind registry, build
scripts or mounted binaries. It uses two new source copies, registries
and targets and a separate read-only executable. The private reader
also checks the filesystem identities, seven Rust tests per build
and the three executable copies. A public-only read leaves local
test counts unknown. Do not infer inference or delivery from either
build verification.

```sh
set -e
revision=d1da9c4c51f65902b0e00567db9ec4c484190e49
build="$P/ft25/intake_build.py"
python3 -B "$P/ft25/test_intake_build.py"
python3 -B "$build" inspect "$revision"
```

The initial specification hashes to
`b7cacc6730ced4ebddb48fb8999627ddbf6deabdd3ce01086ed711f5b2caa3bf`.
Five pre-build checks passed. Use a new private store with the
verified toolchain and registry and no existing V7 target.
Only start a build when the earlier resource-consuming job has exited.
Keep the first failure. Any source change needs a new revision and
build pair before use.

```sh
python3 -B "$build" build "$revision" "$R" first
receipt="$R/ft25/clean_intake_first/verified"
python3 -B "$build" verify "$revision" "$receipt" "$expected" "$R" first
```

## Intake executable identity

Both M71 clean targets and the staged binary match at 1,044,480
bytes, SHA-256 `33bfaac845fa12709e4882b89a93a2589555d43dcc4b394d0e018d45da11013a`.
Build steps took 41.086 and 33.427 s. Both targets passed formatting,
seven Rust tests and Clippy. The private reader checked the toolchain,
sources, registry, two target roots and three copies. Use this
[build receipt](../evidence/ft25_intake_build.json) for the four
positions. The earlier host remains unchanged.

```sh
revision=d1da9c4c51f65902b0e00567db9ec4c484190e49
expected=e03814f9cdff80501bdb2407352813b6c26a57b2841eea8fe8e2bbca41b7b017
approved=33bfaac845fa12709e4882b89a93a2589555d43dcc4b394d0e018d45da11013a
receipt="$P/evidence/ft25_intake_build.json"
python3 -B "$P/ft25/intake_build.py" verify "$revision" "$receipt" "$expected"
python3 -B "$P/ft25/intake_build.py" verify "$revision" "$receipt" "$expected" "$R" first
```

The second verification needs both private builds. This check has
no model or queue results. Wait for the independent reader before
running the complete comparison.

## V7 observation and public readback

The [private observer](intake_observe.py) reconstructs all burst
permissions, challenges and credit counts from the closed process
receipts, including the initial cold lookup, one issue per physical
submission and revocation of all 13 owners. The Rust controller
validates the live process ancestry during the trial. Offline readers
can check its recorded binding and the complete source and executable
pins. They cannot recreate a live process check. Worker addresses,
local clock origins, boot values and challenges stay private.

The [public comparator](intake_compare.py) verifies each 133-ticket
timeline. The cold lookup uses its own origin. Every other duration
starts at the common burst arrival. An issued permit must precede
submission. Each deferred permit must fall inside the preceding owner
callback and its submission must follow completion. Source wait runs
from arrival to submission, including permit wait. The remaining
budget is rounded down. Host readback ends at the verified controller
reply. Supervisor queue, native and preflight durations are nested
inside elapsed time. Per-request waits can overlap and must never
be added to the total wall measurement.

A null response means an observed busy refusal. Missing history fails
validation. Compare every delivered rank, citation, response, normalized
vector hash and token count against all twelve registered historical
calls. Compare lexical vector hashes across positions independently.
Charge drift and keep the denominator. Join by owner and position in
that owner's queue when reversing order. For each index owner count
other index completions before its first service or between successive
returns, even when its next job is still held at source. Report the
largest such interval and the completion counts separately. A busy
response earns no successful latency. All times include the actual
policy waits and all rejected work in the arm cost.

```sh
set -eC
for test in spec host build compare
do
  python3 -B "$P/ft25/test_intake_${test}.py"
done
revision=$(git rev-parse HEAD)
# Launch the four registered positions in order once, as above.
out="$R/ft25/intake.public"
python3 -B "$P/ft25/intake_compare.py" publish "$R" "$revision" "$approved" > "$out"
expected=$(sha256sum "$out" | cut -d ' ' -f1)
python3 -B "$P/ft25/intake_compare.py" verify "$out" "$revision" "$approved" "$expected"
```

For public verification use the published hash, checkout, binary
and file independently. The command above tests local round trip.
The first synthetic fixture imported the worker field list from the
wrong host module. Only the fixture changed. The [eight observer
checks](test_intake_compare.py) now pass alongside fourteen schedule,
build and host checks. The eleven producer identities and twelve old
calls validate. No V7 live trial credit at this checkpoint.

## V7 measured admission

The [public receipt](../evidence/ft25_intake.json) covers all 532
offers, including eight refusals. The checkout was
`e2ecb95b68d978f1018e100de1b9b6a96e9d9ce3`.
Controller source `d1da9c4c51f65902b0e00567db9ec4c484190e49`
uses the verified binary below. Verify from the repository root
with `P=research/cloud_ai_runtime`.

```sh
python3 -B "$P/ft25/intake_compare.py" verify "$P/evidence/ft25_intake.json" \
  e2ecb95b68d978f1018e100de1b9b6a96e9d9ce3 \
  33bfaac845fa12709e4882b89a93a2589555d43dcc4b394d0e018d45da11013a \
  531fec939470318ab51a2c091166f19a3483b40c92e900e2a76a4b845dea317b
```

The verified summary including newline hashes to
`ff89d9387be38d797282d190b65e5b33fc6a36c1d28265bb2dd301d8522a504d`.
The 22 synthetic and build checks also passed.

| Position | Cold lookup ms | Burst lookup outcomes in ms | Wall s |
| --- | ---: | --- | ---: |
| Eager AB | 5985.603 | 4 busy | 170.049 |
| Window AB | 8464.824 | 1114.287, 2200.327, 3293.418, 4356.595 | 173.601 |
| Window BA | 9714.944 | 1086.991, 2152.080, 3221.361, 4306.475 | 172.715 |
| Eager BA | 9016.210 | 4 busy | 171.744 |

All eight eager burst lookups were refused at the full queue.
Refusal P50 was 13.854 ms and the maximum was 16.174 ms.
Successful latency is undefined for that group. One outstanding
batch per index owner admitted all eight lookups. All were correct,
with P50 2200.327 ms and maximum 4356.595 ms. There are too few
lookup observations for P95. Both paths delivered 2/2 cold and
256/256 index batches correctly. Each order had 129 common deliveries
with identical full responses, lexical and normalized vectors, ranks,
citations and counts. Reversing order introduced no differences.
Each of the eight index owners received 16 correct returns in every
position with at most seven intervening index completions. Jain's
index was 1.0 on completion counts. This says little about elapsed
wait, which includes the quiet period.

| Both positions combined per mode | Eager | Window |
| --- | ---: | ---: |
| Correct batches / offered | 258/266 | 266/266 |
| Input tokens | 35604 | 36708 |
| Wall s | 341.793 | 346.316 |
| CPU s | 1142.164 | 1151.165 |
| Correct batches per wall minute | 45.291 | 46.085 |
| Wall s per correct | 1.325 | 1.302 |
| CPU s per correct | 4.427 | 4.328 |
| Peak process tree KiB | 1657912 | 1657652 |
| Verify / load s | 2.108 / 10.417 | 2.058 / 13.748 |
| Preflight / native / cleanup s | 5.082 / 282.255 / 0.063 | 5.057 / 283.302 / 0.068 |
| Index source wait P50 s | 0.008 | 86.298 |
| Index supervisor queue P50 s | 90.614 | 7.592 |
| Index end-to-end P50 / P95 s | 91.888 / 156.566 | 95.137 / 157.657 |

Each position had one worker start, all 13 revocations, zero
survivors, no timeouts and no pressure events. Much of the wait
moved to the producer. Total wall and both index percentiles
regressed. The service gain is specific to the registered saturation
pattern. Prefer this opt-in bound for protecting interactive lookup
during that burst when the longer index wait is acceptable. Keep the
source deadline and all deferred work visible. Remove the admission
controller to return to eager submission with the frozen M22 worker.
There is no general inference speed claim or change in defaults.
