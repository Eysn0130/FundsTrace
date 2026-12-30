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
