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
