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
