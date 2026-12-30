# V9 · Keeping the two first judges busy

This is a separate CPU experiment after M22 and V6, V7 and V8. The
question is whether a queue of unrelated, already authorized first
pairs can finish sooner without loss of correctness. The previous
[development probe](../evidence/judge_profiles.json) is only a reason
to test. On the same four inputs one-thread D1 took 5.493 seconds on
average. Three-thread D3 took 10.519 and one-thread D3 took 17.086.
D3 was slower in each matched comparison against D1 at 1+3. Letting D1
start earlier by itself could leave the bottleneck unchanged. Separate
that effect from a second or third independent D3 process. This cannot
accelerate a single D3 request by splitting it across workers.

## Registration before implementation

Run [lane_plan.py](lane_plan.py) and [the four controls](test_lane_plan.py)
with Python 3 and bytecode disabled. The canonical plan with trailing
newline hashes to `b0adb5d5c46d318c0c6835dc4b9a5fa04b8b829f271e141c55f074e55646c7b3`.
Both scripts passed against the original byte-matched observations.
There is no measured V9 result at registration.

| Profile | D1 | D3 | Reserved MiB including guard | Difference from preceding profile |
|---|---:|---:|---:|---|
| serial | 4 | 4 | 8192 | Original M22 sequential execution |
| paired13 | 1 | 3 | 8192 | M22 simultaneous execution and thread split |
| barrier | 1 | 3 | 8192 | New supervisor, still wait for both before next pair |
| ahead | 1 | 3 | 8192 | Each free role may start the next independent owner |
| unit | 1 | 1 | 8192 | Change D3 thread count alone |
| two | 1 | 1 each × 2 | 11776 | One additional D3 process |
| three | 1 | 1 each × 3 | 15360 | Another D3 process |

Run these seven cold processes or groups in table order, then in exact
reverse order with fresh processes. Compare adjacent profiles and every
profile with serial. Keep the original M22 binary and launched workers
immutable. Require b12548 CPU, one slot per server, 8192 context and
batch, original params, weights, structured choices, all probabilities,
confidence and zero output tokens on both calls. No cache, chat, tool,
retrieval, DSH or GPU work in these positions. At most four configured
inference threads active. Charge each process in the M22 envelope even
if file pages are shared. Preserve a 2048 MiB reserve plus live unrelated
use, check before starting and dispatching, and withhold results at hard
pressure. Report refused widths. Never change width to save an offer.

* Development uses the 24 unchanged packets validated by
  [freeze_check](../score.py), six separate session owners per wave.
  Each original wave is followed by its complete choice reversal under
  fresh bindings. Use the plan's deterministic order for all profiles.
* If the development series closes with valid evidence, register a
  separately generated fresh block from [sourcebook](../sourcebook.py).
  Use a new random 192-bit seed, 12 original sources plus their 12
  reversals, three owners per wave. Commit and verify a public
  commitment before starting. Audit independently before collection
  and again at reveal. Keep the two sets separate.
* In each set, 336 offers in 14 positions. Never mount the oracle,
  prior results, scoring code or seed in inference. Pin every position
  before opening any answers. Preserve a partial series and stop that
  series on an unsealed arm. Retain all failures, including timeouts,
  in their original positions. No replacement or retry.
* Start each wave at one host monotonic origin before submission,
  including first worker load in the first wave. Use 180 seconds
  through receipt, including queue time, with the 120-second worker
  startup limit still binding. One outstanding pair per session.
  Dispatch in role FIFO order. A pair requires both complete results
  for the exact owner and original request under current authorization.
  Timed out, cancelled, stale or interrupted requests are ineligible.
  Check process generation and teardown independently.

## What would count

Report end-to-end both-correct pairs per minute and CPU seconds per
both-correct pair. Charge launch, preparation, every failed offer,
teardown and verified readback. Also show same-input response, token,
choice, probability, confidence, threshold crossing and route changes
at **both** existing cutpoints. Keep mandatory abstentions, proposal
errors, exact original counts and per-currency scaled totals, source
and rival checks. No missing, duplicated or reordered inputs. No
permitted numerical drift or gate changes for an equivalence claim.
Compare to the original serial runs including repeat instability.
Use both orders. A single faster visit cannot qualify a recommendation.

Separate cold and warm arrival-to-readback, queue, load, first-judge
latency, role overlap, completion order, worst owner wait, refusal and
timeout rates, process starts, CPU and peak memory. Use nearest-rank
P50, maximum and P95 only with at least 20 observations. Do not call
zero-output judge timing generative speed. Report any throughput and
tail tradeoff. A diagnostic proposal never establishes correctness of
a business decision. There is no authority to adopt or write. Leave
the ordinary path unchanged and omit V9 to roll back.

## Isolated controller and build procedure

The [Rust controller](lanes/src/lib.rs) accepts a wave of three or six
independent sessions from the trusted host. The [executable](lanes/src/main.rs)
emits a per-process challenge and its own SHA-256. A wave binds this
challenge, the strictly increasing sequence, common monotonic origin
and expiry, and each original scope, source, permission, request and ID.
A callback must match the single outstanding request in that slot. Each
pair is consumed once. The two native replies remain distinct. The
[wire reader](lanes/src/receipt.rs) checks zero output tokens and the
full rival set. D1 uses top probability and D3 uses normalized entropy.
A 90/10 D3 reply with confidence 0.9 is ineligible on this build.

Each [worker](lanes/src/process.rs) starts the unmodified Python adapter
in its own process group. Each group exposes one b12548 server with
an attested birth, parent, model and launch profile. The controller
rechecks identity, quota, the cold envelope and hard live pressure.
A separate bounded input writer keeps the clock owner responsive
when a pipe fills. Revocation, cancellation, lost ownership, missed
deadline or worker failure ends that controller. The trusted host
must also verify the returned data, clock and current permission
before accepting either leg. No supervisor can authorize a posting.

The recovered source, saved separately before testing, matched the
files tested. On the idle VM 13 offline Rust tests, formatting, Clippy
with warnings denied and nine Python plan and release controls passed.
The [schedule tests](lanes/tests/controller.rs) cover opposite arrival
orders, 160 six-owner schedules, expiry, pressured profiles, stale
callbacks, cancellation after one leg, rebind, wrong confidence and
rival loss. These are software controls. They establish no timing claim.
The [lockfile](lanes/Cargo.lock) adds the local package only to the
M69 dependency set, SHA-256
`359ec8a2d8ab66d967eb6a63c34c49132a91383900fabb0751f224143661ac5a`.

Use [the release driver](lanes_build.py) with the exact source revision
on an idle host. It checks all 34 build inputs, the original batch
receipt, 24 pinned registry archives, virtual paths and compiler tools.
It requires two fresh private sources, registries and target directories.
Use an unused label and never replace an existing target. Each root
must pass release build, formatting, all tests and Clippy offline.
Verify the two ELF files and the separate staged copy byte for byte.
The program has no production entry point.

```sh
set -eC
python3 -B "$P/ft25/test_lane_plan.py"
python3 -B "$P/ft25/test_lanes_build.py"
script="$P/ft25/lanes_build.py"
python3 -B "$script" inspect "$revision"
python3 -B "$script" build "$revision" "$R" first
file="$R/ft25/clean_lanes_first/verified"
python3 -B "$script" verify "$revision" "$file" "$receipt_sha256" "$R" first
```

## Pinned V9 binary

The [build receipt](../evidence/ft25_lanes_build.json) covers two
independent offline builds at the M94 source. Both passed 13 tests
each, formatting and Clippy with warnings denied. Compilation took
36.475 s and 36.347 s. All three files were 1,302,568 bytes and matched
byte for byte. Only virtual build roots appear in the receipt. No
model trial was active. Use this pin for subsequent native checks.

```sh
revision=814799d6533e9757c260e6f66fe9190500f9671a
receipt_sha256=a556883df589a0472b552a0c2ea9d024191d4ab8cb435677732df67f618f154d
approved=95bf5ac626247a1c7e8fba2adc1110310cbce4c3dc83eb3317bec137176a9c16
file="$P/evidence/ft25_lanes_build.json"
python3 -B "$P/ft25/lanes_build.py" verify "$revision" "$file" "$receipt_sha256"
```

Append `"$R" first` for comparison with both private builds and the
staged copy. Check the returned identity against `approved`. Any drift
ends qualification. These pins leave every earlier binary unchanged.

## Host and independent evidence

The [operator](lane_panel.py) pins the source tree, builds, workload
generator, existing scorers, release reader, script dependencies and
the 14 positions. It starts [the host](lane_live.py) in a fresh
loopback-only PID and network namespace with explicit, read-only
mounts. Only registered data and executables enter. The host cannot
see the commitment, secret seed, answer key, scorers, earlier logs or
unrelated tools. Every generation binds a live adapter, process group,
server, owner, executable, flags, launch record and loopback listener.
Before accepting a result the host checks the original input, complete
response, authority, deadline and both workers. A missed host deadline
withholds the return even if the server later produces output.

Control and candidate use the same first arrival before supervisor
startup. Each subsequent wave has a new origin before any of its
submissions. M22 receives the remaining whole milliseconds, rounded
down. V9 receives the absolute cutoff once. Reversal changes the
binding. No replacement, load splitting, result cache, shorter
request or budget reset. A refusal stops that series. The boundary
reader checks the stamp chain and an optional answer-free refusal
summary. It cannot award correctness and never opens measurements.
After a reconnect use the boundary reader before any further action.
An interrupted position must remain closed to scoring.

The [private reader](lane_results.py) requires complete, ordered
materials and stamps before recomputing every label, original value,
currency sum, row identity and rival. Choice, probability vector,
confidence and zero generated tokens are checked independently on
each role. [The public reader](lane_verify.py) checks the inventory,
latencies, FIFO, ownership, overlap, generation, capacity, counts and
comparisons using only the committed projection. Historical comparison
uses ordered response digests from all four
[original development runs](../evidence/judges-dev.json).
It is inapplicable to fresh sources. The public verifier cannot
re-observe a live process or recalculate omitted answers.

All row clocks are offsets from the wave origin in nanoseconds.
`rank` is the completion order within that wave. `queue` retains
the M22 supervisor field in nanoseconds, null on V9. Control issue
means submission of the pair. V9 issue means sending one role.
Use arrival to native start for a common comparison. Native intervals
cover the full non-generative request. Distinct-owner overlap counts
wall time once while at least two owners have live native calls.

Per visit charge the preparation of one complete input set, collection
from resource checks through namespace exit and binary readback, and
the final independent read of the position. Report namespace wall
separately. CPU includes namespace child accounting and measured
preparation and readback process CPU. Namespace setup by the outer
launcher and the sampler's own CPU are outside that child count.
RSS is sampled every 50 ms. Aggregate tree RSS can count mapped pages
more than once. Anonymous RSS and memory events are separate. Check
the minimum slack beyond the complete admission envelope on V9.
No equivalent telemetry is inferred for M22.

## Required controls before collection

Run [the seven controls](lane_controls.py) once in order. Each uses
the M79 development packet in three distinct grants. The
[fault host](lane_fault.py) verifies server ownership and an established
local connection. For the three signal tests it uses a process
descriptor for the rechecked D3 child inside that isolated namespace.
It cannot signal an existing external job.

1. Drop the trusted input pipe while both roles have been dispatched.
2. Withdraw the live grant before delivery.
3. Stop D3, wait for the next D1 dispatch, then cancel the half pair.
4. Terminate only the owned D3 worker during a request.
5. Stop D3 and keep the full 180-second cutoff while D1 continues.
6. Complete three pairs on the widest profile. Send new IDs with the retired grants.
7. Reopen the controller and present the old boot challenge before load.

Require no subsequent pair delivery, no surviving worker and the
specific refusal for each control. Preserve differing worker-exit
codes. Keep any prior response drift. None of the controls is a
throughput sample or a retry of an earlier attempt.

```sh
set -eC
umask 077
for part in lane_plan lanes_build lane_host lane_verify lane_readback
do
  python3 -B "$P/ft25/test_${part}.py"
done
ref=$(git rev-parse HEAD)
program="$P/ft25/lane_controls.py"
python3 -B "$program" exercise "$R"
python3 -B "$program" publish "$R" "$ref" > "$R/ft25/lanes_controls.public"
```

### Two independent commitments

Only after the control check, choose `family=development`.
Use `family=fresh` once the development set has closed and verified.
The second commitment uses a new 192-bit draw outside the checkout.
Do not reuse the historical partial M22 experiment or its inputs.
These programs expect the isolated lab root from [RUN.md](../RUN.md),
a verified development set and the dedicated verified binaries above.

```sh
set -eC
umask 077
panel="$P/ft25/lane_panel.py"
frozen="$R/ft25/lanes_${family}.freeze"
python3 -B "$panel" freeze "$R" "$family" > "$frozen"
python3 -B "$panel" check "$R" "$family" "$frozen"
```

Review the aggregate-only commitment. Publish it under
`evidence/ft25_lanes_${family}_frozen.json` and verify the exact remote
commit before any exposure. Keep checkout, workload and binaries
fixed throughout that series.

```sh
spec="$P/evidence/ft25_lanes_${family}_frozen.json"
ref=$(git rev-parse HEAD)
python3 -B "$panel" check "$R" "$family" "$spec"
python3 -B "$panel" run "$R" "$family" "$spec" "$ref"
python3 -B "$panel" boundary "$R" "$family" "$spec" "$ref"
out="$R/ft25/lanes_${family}.public"
python3 -B "$P/ft25/lane_results.py" "$R" "$family" "$spec" "$ref" > "$out"
```

The synthetic readback tests exercise the measurement arithmetic
with artificial events in a temporary directory. They never start
a server and earn no performance credit. Live execution and public
verification are separate steps.

Before exercising any new model process, all 30 plan, build, host
and readback checks passed. The operator matched the 17 earlier
immutable source inputs, both independent binaries, the staged copy,
24 development packet identities, 36 original rows and the M79 prior.
There are 35 ordered comparisons per complete set. This preparation
does not qualify a measured profile.

## V9 live process controls

The [control receipt](../evidence/ft25_lanes_controls.json) covers
the seven positions launched from
`c0570cab84e6aa47149753e0da32feb35a90807b`.
The Rust controller was the independently reproduced M94 release.
The original 743-byte M79 synthetic development packet entered each
namespace without its expected answers. All observations below are
Linux CPU controls. None contributes an offer to either queue study.

| Intervention | Code | Native starts | Origin to closed ms | Trigger to closed ms |
| --- | --- | ---: | ---: | ---: |
| Lost host | host_lost | 2 | 6264.543 | 66.942 |
| Withdrawal | withdrawn | 2 | 3886.971 | 84.711 |
| Partial pair cancellation | cancelled | 2 | 9511.332 | 58.627 |
| Owned worker terminated | worker_exited | 2 | 3974.627 | 70.087 |
| Full deadline | timeout | 2 | 180053.439 | 176471.485 |
| Retired grants | old_generation | 4 | 36392.145 | 106.288 |
| Retired boot | reopen | 0 | 6.725 | 0.215 |

There were 14 native launches, no pair delivered after intervention
and no immediate or delayed survivors. D1 reached the second owner
while D3 was stopped in the cancellation test and reached both
remaining owners in the expiry test. Stopping D3 at 3581.954 ms
did not restart the expiry budget. The closed notice arrived
53.439 ms after the cutoff. The three valid pairs before rebinding
matched both original M79 response digests in all three scopes.
Peak sampled tree RSS was 10,244,912 KiB on that four-process
profile. The seven collections took 241.746 wall seconds and
180.430 namespace child CPU seconds. No cgroup maximum events
or OOMs. Each intervention has one observation, with no P95 claim.

The first four triggers were pipe closure, grant withdrawal, explicit
cancellation after the first D1 callback, and termination of the owned
D3 server. The expiry clock starts before launching the controller.
Closing time includes native cleanup. The last two challenges used
retired grants and a retired boot respectively. A rejection can
invalidate the whole wave. It cannot grant a partial answer.

```sh
python3 -B "$P/ft25/lane_controls.py" verify "$P/evidence/ft25_lanes_controls.json" \
  c0570cab84e6aa47149753e0da32feb35a90807b \
  f7fd69a7e9396c31b0c3ca8c72f3ed5a164b4e627d2021dc3f2ef8e8eaa93031
```

Keep this control package separate from throughput and financial
readback. The private process and permission identifiers stay in
the closed measurements.

## V9 development commitment

[Commitment](../evidence/ft25_lanes_development_frozen.json) SHA-256
`254a62be7c922d61971e2a2da147e3747c63f980b06088bd21024f737e63f50d`.
The operator ran at
`c9a77a419ae8b395e7a9265ab248d7a99411489a`.
Use the subsequent commit containing this commitment as the trial
checkout. All 14 positions, 336 offers and 35 comparisons are bound
before exposure. Verify the published file against the independent
private copy and the pinned sources using `check` above. No results
were collected at registration. Only the original development inputs are eligible.
No earlier incomplete trial may contribute a result.

## V9 development results · six owners per wave

The [sealed development readback](../evidence/ft25_lanes_development.json)
covers 336 scheduled pairs, 672 native calls, 34 native launches and
14 cleanly closed positions. No denial, timeout, memory pressure
event, survivor, replacement or extra attempt. The last chain
digest was `a542e24d3ddceda7fe16c310be47bb6a73f65c39321af5774cb64af02b9aa165`.
Both the M22 and V9 controllers ran on the same Linux CPU allocation.

**Keep serial as the reference.** No other profile beat its end-to-end
rate in both orders. Two D3 processes had the highest pooled rate,
2.54% above serial. They lost 9.29% in the first order and gained
18.22% in reverse. Compared with serial their P95 rose 7.61%, sampled
tree RSS rose 58.94% and CPU seconds per correct pair fell from
57.688 to 43.479. On these visits the native D3 P95 changed from
37.436 to 18.200 s while total worker verification and loading
increased from 13.61 to 15.28 s. The difference is visible in
inference. These clocks cannot attribute it to a specific cause.

| Profile | Both correct/min forward / reverse | Pooled | Charged s | CPU s/correct | Peak tree / anonymous GiB | Host verified P50 / P95 / max s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 3.437 / 3.496 | 3.466 | 484.708 | 57.688 | 4.490 / 1.064 | 37.997 / 60.971 / 69.075 |
| paired13 | 3.264 / 3.300 | 3.282 | 511.946 | 57.640 | 4.490 / 1.062 | 38.028 / 65.872 / 69.839 |
| barrier | 3.207 / 3.320 | 3.263 | 514.939 | 56.813 | 4.489 / 1.062 | 36.611 / 66.309 / 66.881 |
| ahead | 3.295 / 3.231 | 3.263 | 514.907 | 55.664 | 4.490 / 1.062 | 41.755 / 65.794 / 67.771 |
| unit | 2.026 / 1.916 | 1.970 | 852.988 | 40.999 | 4.490 / 1.062 | 65.773 / 112.445 / 118.932 |
| two | 3.118 / 4.133 | 3.554 | 472.685 | 43.479 | 7.137 / 1.326 | 38.331 / 65.613 / 76.314 |
| three | 3.393 / 3.353 | 3.373 | 498.072 | 62.968 | 9.785 / 1.590 | 37.834 / 65.280 / 67.885 |

Charges include collection, preparation and post-run readback. CPU
uses child usage plus preparation and readback CPU. The table has
48 offers per profile. Each visit repeats the same 24 inputs.
Sampled tree RSS can count the same file pages more than once.
The memory check debits full envelopes. The four-process controller
had as little as 182 MiB above its reservation including the 2 GiB
guard. Do not extrapolate to a smaller host.

| Profile | First native start P50 / P95 / max s | First judge P50 / P95 s | Cold verified P50 / max s | Warm verified P50 / P95 s | Multi-owner overlap s | Most places overtaken |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 28.695 / 50.976 / 59.385 | 30.433 / 52.707 | 40.443 / 69.075 | 29.882 / 60.050 | 0 | 0 |
| paired13 | 25.133 / 54.404 / 60.100 | 34.062 / 61.539 | 38.028 / 69.839 | 32.079 / 63.376 | 0 | 0 |
| barrier | 24.859 / 55.287 / 56.894 | 33.761 / 61.527 | 36.611 / 66.881 | 33.510 / 65.150 | 0 | 0 |
| ahead | 16.221 / 42.023 / 48.577 | 24.135 / 49.918 | 42.313 / 67.771 | 41.415 / 65.794 | 252.082 | 0 |
| unit | 14.882 / 31.933 / 39.688 | 20.045 / 39.687 | 72.375 / 117.052 | 65.480 / 112.445 | 235.346 | 0 |
| two | 15.397 / 37.364 / 42.052 | 20.642 / 42.169 | 39.367 / 76.314 | 33.084 / 63.697 | 437.581 | 2 |
| three | 5.412 / 37.762 / 40.719 | 24.929 / 49.794 | 40.726 / 67.885 | 34.375 / 62.487 | 469.610 | 3 |

Times start at wave arrival. The two cold waves contain 12 offers and
the warm waves 36. Cold means new processes. OS page caches were left
alone. The original supervisor measured internal queue P50 / P95
of 28.691 / 50.974 s serial and 25.126 / 54.402 s paired. For V9 use
the common arrival clock and the role issue times in the receipt.
The ahead controller overlapped owners for 252.082 seconds versus
zero with the barrier. This reduced first-judge latency but left
the pooled correct rate nearly unchanged. The widest controller
reached four simultaneous native calls, with no owner loss. Every
wave finished within its limit. Caching was disabled and the first
judges returned zero output tokens. No separate hit count was reported.

### Development agreement and retained errors

All 35 comparisons matched exactly for role replies, choices,
probabilities, confidences, input tokens, threshold crossings,
correctness and routes. Both visits per profile matched the earlier
development role digests. Each profile counted 9,816 D1 and 19,728
D3 input tokens. D1 was correct on 36 of 48 and D3 on 28. Both
were correct together on 28, including 16 of 36 required abstentions.
D3 changed its choice on four reversal comparisons per profile,
D1 on none. Twenty required abstentions per profile did not get
the right response from both models. Do not use agreement alone.

Both locked cutpoints returned twelve correct proposals, zero
incorrect proposals, twelve disagreements and eight weak pairs per
profile. The lower cut had 14 abstentions and two weak abstentions.
The higher had four and twelve. Correct proposals per minute were
1.485 serial and 1.523 with two D3 processes. Neither measures a
settled task. All financial writes and business verification remain
unmeasured. The source audit retained 36 distinct original rows,
with counts and exact scale-two totals in minor units.

| Currency | Count | Minor units |
| --- | ---: | ---: |
| CNY | 16 | 4000000000000089068 |
| EUR | 15 | 4000000000000067035 |
| USD | 5 | 1000000000000022499 |

### Recheck the development projection

Run from the dedicated checkout root with `P=research/cloud_ai_runtime`.
The verifier checks the published positions and the exact commitment
at collection revision `f1e13934d72eae13b83617d538afa0f7cc1d0fa7`.
No model, unpublished label or mounted worker is needed.

```sh
python3 -B "$P/ft25/lane_verify.py" "$P/evidence/ft25_lanes_development.json" \
  37ac18eb257923cfcfbef8dea661141355fd1f62f27fd2bcaf7bfb1c268fe197 \
  "$P/evidence/ft25_lanes_development_frozen.json" \
  254a62be7c922d61971e2a2da147e3747c63f980b06088bd21024f737e63f50d \
  f1e13934d72eae13b83617d538afa0f7cc1d0fa7
```

The verified summary including newline hashes to
`ef932a426d421b45de8bb5f425fab8e2cdd383fd216be023ae5641660d08cdc0`.

## V9 fresh commitment

[Commitment](../evidence/ft25_lanes_fresh_frozen.json) SHA-256
`6b39c4a12390c6f87fccfbad6ae90729a387d19e8f785cdad5d78cff4076b05e`.
The operator ran at
`3f0116d96e55b7a6051391c7894c63cc5dc9a56d`.
Use the subsequent commit containing this commitment as the trial
checkout. All 14 positions, 336 offers and 35 comparisons are bound
before exposure. Verify the published file against the independent
private copy and the pinned sources using `check` above. No results
were collected at registration. Only this new source draw is eligible.
No earlier incomplete trial may contribute a result.

## V9 separate fresh results · three owners per wave

**Keep serial as the reference.** The [complete projection](../evidence/ft25_lanes_fresh.json)
contains 336 offers and 672 typed native calls. Every profile reproduced
the serial responses, including the failures on required abstentions.
Three D3 processes improved correct pairs per minute in both orders
on this draw. Two D3 processes lost in both. Neither result establishes
a reliable desktop setting across both studies.

The collection used the [independent commitment](../evidence/ft25_lanes_fresh_frozen.json)
at M103. All 14 positions closed before reveal. The last stamp was
`e39208c16d63b5fe259b65b92b9a7f4566a68a897d83938b6569d9a5b11bb393`.
The monitoring connection broke during the fourth position. After
reconnection the original job was still running, the third stamp matched
and the checkout was unchanged. No replacement, retry or tuning. The
series had 34 native launches, zero denials, timeouts, pressure events,
OOMs or surviving processes. The interrupted M22 campaign remains
unopened. Its different denominator is unchanged.

### Correctness and abstentions

Each row below aggregates both orders on the same 12 original questions
and 12 reversals, 48 offers per profile. D1 got 16 right, D3 got 12
right and both were right on 12. **None of the 24 mandatory abstentions
got two correct replies.** D1 changed choice on two reversal comparisons
and D3 on none. All 35 runtime comparisons preserved complete responses,
probabilities, confidence, tokens, gates and routes. The two cuts gave
different results on the same answers.

| Existing cut | Disagree | Weak | Correct proposals | Incorrect proposals | Incorrect on mandatory holds |
| --- | ---: | ---: | ---: | ---: | ---: |
| 0.75 | 20 | 20 | 4 | 4 | 4 |
| 0.9204599109258311 | 20 | 28 | 0 | 0 | 0 |

The last column is a subset of incorrect proposals. No threshold was
changed. The lower cut yielded 0.267 correct proposals per minute
serial and 0.280 with three D3 processes, with an equal rate of wrong
proposals. All eight offers remain proposals. Formal adoptions and
settlements in this experiment were zero. Business verification,
financial writes and cost per settlement remain unmeasured.

The independent source audit reconciled 52 original transaction rows
before collection and at reveal, including every rival. Count them
once regardless of reversals, repeats or controller count. All units
here use scale two. The CNY sum exceeds signed 64-bit range.

| Currency | Originals | Minor units |
| --- | ---: | ---: |
| CNY | 20 | 13000000000014965339 |
| EUR | 5 | 2000000000008414044 |
| GBP | 17 | 5000000000056156002 |
| JPY | 4 | 1000000000000019179 |
| USD | 6 | 5000000000004809405 |

### Service costs and fairness

| Profile | Both correct/min forward / reverse | Pooled | Charged s | CPU s/correct | Peak tree / anonymous GiB | Host verified P50 / P95 / max s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 0.816 / 0.789 | 0.802 | 897.473 | 271.393 | 4.577 / 1.150 | 37.049 / 59.682 / 61.862 |
| paired13 | 0.781 / 0.696 | 0.736 | 978.229 | 257.573 | 4.573 / 1.149 | 38.671 / 69.448 / 74.234 |
| barrier | 0.826 / 0.764 | 0.794 | 906.929 | 242.350 | 4.575 / 1.149 | 37.084 / 60.403 / 66.592 |
| ahead | 0.736 / 0.754 | 0.745 | 966.775 | 248.970 | 4.576 / 1.149 | 41.898 / 66.137 / 68.379 |
| unit | 0.482 / 0.461 | 0.471 | 1529.220 | 174.947 | 4.573 / 1.149 | 61.099 / 110.768 / 126.575 |
| two | 0.676 / 0.604 | 0.638 | 1128.212 | 219.016 | 7.271 / 1.455 | 57.080 / 83.269 / 97.852 |
| three | 0.846 / 0.835 | 0.840 | 856.674 | 215.662 | 9.967 / 1.761 | 46.136 / 57.615 / 58.119 |

Charges cover preparation, all positions, cleanup and independent
readback. The source denominator is small. The two visits repeat
the same questions. Compared with serial, three D3 workers raised
correct throughput by 3.70% forward and 5.81% in reverse, 4.76%
pooled. CPU seconds per correct pair fell by 20.54% and verified
P95 fell by 3.46%, while median latency rose by 24.53%. Peak sampled
tree RSS rose by 117.75% and anonymous RSS by 53.11%. Shared file
pages can be counted repeatedly. At the minimum only 157 MiB was
left above the reservation including the 2 GiB guard. Do not infer
enough room for a busy 16 GiB desktop.

| Profile | First native start P50 / P95 / max s | First judge P50 / P95 s | Cold verified P50 / max s | Warm verified P50 / P95 s | Multi-owner overlap s | Most places overtaken |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 17.101 / 38.743 / 45.599 | 21.471 / 43.463 | 43.664 / 61.862 | 36.945 / 59.064 | 0 | 0 |
| paired13 | 18.420 / 45.324 / 52.218 | 33.413 / 62.235 | 41.713 / 74.234 | 38.186 / 66.101 | 0 | 0 |
| barrier | 16.662 / 39.742 / 43.026 | 27.867 / 51.718 | 38.287 / 57.616 | 35.314 / 60.403 | 0 | 0 |
| ahead | 10.612 / 35.277 / 37.459 | 22.639 / 53.928 | 42.358 / 60.092 | 41.254 / 66.137 | 292.271 | 0 |
| unit | 10.071 / 28.351 / 33.249 | 21.308 / 43.094 | 60.243 / 89.902 | 61.099 / 110.768 | 361.523 | 0 |
| two | 0.004 / 30.637 / 33.447 | 24.656 / 52.155 | 52.240 / 83.269 | 57.080 / 81.438 | 841.825 | 1 |
| three | 0.002 / 5.501 / 5.501 | 20.961 / 32.907 | 42.414 / 57.433 | 46.136 / 57.615 | 739.638 | 2 |

Measure from wave arrival. Each profile had six cold offers and
42 warm offers. Leave OS page caching uncontrolled. The original
internal queue P50 / P95 was 17.099 / 38.742 s serial and 18.418 /
45.323 s paired. The widest controller reached four simultaneous
calls. Native D3 P95 rose from 16.450 s serial to 57.607 s there.
Rapid dispatch does not guarantee rapid per-request service.
All owners finished within the original 180 s. Each profile consumed
19,788 D1 and 35,136 D3 input tokens, zero output tokens. No cache
permission or measured hit count. These are first-judge times only.

The development and fresh studies differ in question mix, token
counts and wave width. Do not pool them or attribute the reversal
to placement alone. Further placement tests require an independent
design with width and inputs held fixed.

### Recheck the fresh projection

Run from the dedicated checkout root with `P=research/cloud_ai_runtime`.
The verifier checks the published positions and the exact commitment
at collection revision `a5d63090eb386d0d200c2c5dca77a1b52eea9815`.
No model, unpublished label or mounted worker is needed.

```sh
python3 -B "$P/ft25/lane_verify.py" "$P/evidence/ft25_lanes_fresh.json" \
  af5ec938b3b4f6d8d6f1afd8b7bd553217dcf0f937c877256ea2bbfb46b33293 \
  "$P/evidence/ft25_lanes_fresh_frozen.json" \
  6b39c4a12390c6f87fccfbad6ae90729a387d19e8f785cdad5d78cff4076b05e \
  a5d63090eb386d0d200c2c5dca77a1b52eea9815
```

The verified summary including newline hashes to
`f2c3a4dd6fc85912b48af7d04aefc79b9ebffacfd48405502972c473cd1ab946`.
