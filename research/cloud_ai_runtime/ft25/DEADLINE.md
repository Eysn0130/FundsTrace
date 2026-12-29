# V8 · Measure failure notification separately from teardown

The [M79 receipt](../evidence/ft25_recovery.json) has a 115 ms
elapsed field on a 50 ms warm pair timeout. [M22](../src/main.rs)
removes both owned workers before emitting a terminal failure. That
field does not identify when the deadline was detected. Test a
separate, opt-in Rust observer that can **only withhold** an answer.
A failure notice conveys no capacity, no completion credit and no
permission to retry. Preserve all earlier binaries and observations.

## Registered before implementation

Follow V7. Use [this plan](deadline_spec.py) with the [M22 pair](../faults.py)
on Linux CPU. The synthetic input is the original first development
packet with 743 UTF-8 bytes. Its SHA-256 is
`859eb777eca6372a3c13747e49e051592b0d08ea55c4d8bb01bb02e5d6feee92`.
Use the same complete, ordered request for both real first judges.
The original source has two CNY and one EUR row with totals 3 and
1 minor units respectively at scale two. Replay every rival and
exactly match both M79 restart responses. Check source identity,
original precision and answers independently after collection. Only
the input and necessary bindings may enter the isolated host. No
oracle, previous result, answer, alternate prompt or tool goes to
a worker. No DSH or business evaluation is being replaced.

Run `observe_a`, `signal_a`, `signal_b`, `observe_b` in that order.
Each position has ten fresh paired supervisors and twenty fresh
first workers. In each cycle make exactly three offers under the
same original synthetic binding. First a cold pair and then a warm
pair at 180,000 ms each. Last, the warm 50 ms interruption probe.
No retries. Each request is a new physical submission. Use M22
`45d5ddae4a68d3425ce01b1b5a3a8c856db098af`, paired and uncached,
executable `4cc957b098534edec7d8cfcc37635b05895675ce877cc94612d8ae6d6f0fe9f3`.
Require b12548, two threads each, one full 8K slot each, zero generated
tokens and both real worker identities. Reuse only processes within
one cycle. No tuning, global caches, simulated delay or budget transfer.

Use the same separate monitor release for both modes. Validate each
warm scope and the live pair before use. Start the original host
budget at dispatch, before sending to M22. The observer receives this
absolute monotonic origin, never a fresh budget after IPC. Keep the
same M22 command and limits. `observe` records the time at the first
M22 terminal receipt. `signal` can also send a separate irreversible
timeout denial as soon as the host cutoff is reached, even if the
native pipe stays quiet. Take the earliest observed failure at the
host, keep each code and time separately and never infer native
failure time from the observer. A busy host can miss either signal.
A late response stays ineligible. Drain the original terminal and
require verified disappearance of both adapters and servers before
retiring the cycle. Never send an additional cancellation to shorten
the original cleanup. No new work is admitted while draining.

## Readback and decision

For each policy retain 20 cold, 20 warm and 20 short offers. Compare
both short-notice latency and time to reaped confirmation from the
same origin. Use nearest-rank P50 and P95 only at 20 or more observations.
Include command and observer costs, CPU and wall seconds, startup,
correct completions, queue, both native durations, overlap, process
peak, pressure, response drift, routes and failures. A short request
is never a speedup. Never count a timeout as a correct result.
The primary comparison is host-observed delay past the 50 ms cutoff.
Report early signals, wrong denials, missing notices, survivors, late
acceptance and real cleanup separately. Keep the existing path if
safety, timing, coverage or worker identity fails. Do not promote
on a faster notice alone. Roll back by omitting the observer.

Use the original development store from [RUN.md](../RUN.md).
The [controls](test_deadline_spec.py) and original readback run with

```sh
python3 -B "$P/ft25/test_deadline_spec.py"
python3 -B "$P/ft25/deadline_spec.py" "$R/dev"
```

The plan and external readback hashes, including the trailing line
feed, are `882b3a7a0e324e728c14305eba923bd52ce1c7091669bc468104599e0048738f`
and `1d09f1977c6932c1f5053c80ef0a320205a7830188577a1e1e7539f9498ba359`.
All three controls passed. No measured V8 result at registration.

## Observer contract

The [library](deadline/src/lib.rs) consumes a one-use attempt on
timer expiry or callback, including failed verification. It checks
the paired input with the existing strict wire validator, hashes
the exact source string, and binds the original permission, session,
revision, issuance, cases, grant, role, runtime, supervisor, controller,
fresh boot and both worker identities. Authorization remains with the
trusted host. Possession of a digest or challenge grants no access.
The [pipe](deadline/src/main.rs) has no worker control, inference,
answer or retry channel. An input thread reads bounded complete
commands while the clock owner waits independently. Every clock uses
Linux CLOCK_MONOTONIC. The warm command roles are always d1 then d3.

1. Attest the real [paired processes](deadline/src/process.rs)
   as children of the unmodified M22 supervisor. Check their process
   generations, parents, C++ executables, release flags and role pins.
2. Prepare one exact request under its original pair binding and
   check the echoed challenge. Begin with the dispatch origin.
3. Consume at most one notice. An expiry retires observation rights
   without conveying either worker answer. A timely observation contains
   the ordered matching response digests for operator comparison only.
4. The host must recheck grants, deadlines and complete M22 data at
   final receipt. Interruptions, malformed frames and a missing observer
   fail closed. Reaping stays with M22. A monitor exit cannot replace
   that check or authorize another attempt.

The standalone [crate](deadline/Cargo.toml) uses the same locked
dependencies as V7. Its [lockfile](deadline/Cargo.lock) at SHA-256
`5328a819f03c6933759c9ba5acd1c315246e5cf17370a1725ceaf4b521317265`
differs only in the local package name. Twelve offline debug tests
passed including clock equality, delayed begin, partial frames,
rebind, cold reopen, invalid runtime, ordered callbacks, cancellation
and withdrawal. Formatting, Clippy with warnings denied and four
[release controls](test_deadline_build.py) passed. The tests are
synthetic. They establish neither release identity nor physical
latency. Use the following [two-root release](deadline_build.py)
on an idle test VM before real observation, with the source commit
containing this crate as `revision`. Use a fresh label for each
attempt. Testing must leave all measured binaries untouched.

```sh
set -eC
python3 -B "$P/ft25/test_deadline_spec.py"
python3 -B "$P/ft25/test_deadline_build.py"
script="$P/ft25/deadline_build.py"
python3 -B "$script" inspect "$revision"
python3 -B "$script" build "$revision" "$R" first
file="$R/ft25/clean_deadline_first/verified"
python3 -B "$script" verify "$revision" "$file" "$receipt_sha256" "$R" first
```

Use the SHA-256 emitted by the build as `receipt_sha256`. The
private check requires separate source, registry and build directories
and equality of all three ELF copies. Release tests must pass for
each target on each build. The fixed virtual mount names are inputs
to the remapped toolchain. No host-specific path belongs in a receipt.

## Paired CPU host

Use the [launcher](deadline_box.py) and [private host](deadline_live.py)
from the repository root after verifying the release and completing V7.
Only four Python dependencies and the host itself enter the isolated
cell along with the two binaries, pinned runtime, manifest, two
verified weights and one scheduled input. The release readback checks
both clean roots and the staged byte copy before each arm. Run only
the four original positions with no checkout or code change in between.
Use the observed build SHA-256 as `approved` and the reviewed release
receipt SHA-256 as `receipt_sha256`. A partial position blocks the
remaining chain and cannot be overwritten.

```sh
set -eC
python3 -B "$P/ft25/test_deadline_host.py"
for position in observe_a signal_a signal_b observe_b
do
  python3 -B "$P/ft25/deadline_box.py" "$R" "$position" "$approved" "$receipt_sha256"
done
```

The operator starts an isolated M22 process in each cycle. A successful
cold request establishes the actual pair. Before each of the two warm
offers, the observer rechecks the live process tree and binary digests.
The host starts both offer clocks before the M22 submit. It sends the
same unmodified millisecond limits. Two readers time the independent
pipes. On a short failure the host checks both processes per role are
absent, then checks the supervisor again. Callback absence after an
independent expiry is expected. A late callback or closed pipe cannot
produce a second terminal. Time allowed for draining does not extend
the offer. On the control path only the native receipt determines the
first failure time. Every time is relative to a single host dispatch or
a clearly identified process phase. The actual setup cost and observer
exit are charged to wall time.

Seven [host checks](test_deadline_host.py) passed, covering input
pinning, ordered comparisons, withdrawal and distinct errors, framing,
retirement and equality at the cutoff. The release input template
at source `316fc84f224d33fc8edf84c03d3f2379a5d0fad9` has SHA-256
`32d9a8a4387b29a6d0be8dbdd91b0988c0d3a79d9029c4de27f4d7c82b9b23df`.
No credit for inference from these checks.

## Independent readback

The [private reader](deadline_observe.py) reopens all four stamps,
predecessor links, materials, complete measurements and process costs.
It checks the original synthetic source and precision independently
and applies the original answer contract to each native leg. Actual
worker checks occur inside the live namespace. The offline verifier
checks the frozen process records, both worker attestations per cycle,
80 distinct observer boots and ordered challenges. It cannot inspect
a departed process a second time. Treat an in-flight deadline refusal
as an observed supervisor failure. It supplies no partial choice,
HTTP completion count, worker prefill time or decode rate.

The [public reader](deadline_compare.py) requires the externally pinned
receipt digest. It recomputes both policies from ordered event times.
It cannot reconstruct raw outputs. Use `revision` for the common
trial checkout, and the approved binary and build receipt digests
above. After collection, review the entire private projection before
publication. Use the verified output SHA-256 as `result_sha256`.

```sh
set -eC
python3 -B "$P/ft25/test_deadline_observe.py"
script="$P/ft25/deadline_compare.py"
report="$R/ft25/deadline.public"
python3 -B "$script" publish "$R" "$revision" "$approved" "$receipt_sha256" > "$report"
python3 -B "$script" verify "$report" "$revision" "$approved" "$receipt_sha256" "$result_sha256"
```

Ten [arithmetic and rejection tests](test_deadline_observe.py)
passed alongside the 14 schedule, host and build controls. The
independent source check and both M79 response identities reproduced
before any V8 collection. The V8
clock fixtures are simulated. Only the separately pinned physical
measurements can establish actual notification or cleanup cost.

## Reproduced observer release

The [build receipt](../evidence/ft25_deadline_build.json) pins the
33 source files, all 24 external dependencies, Rust 1.91.1, target,
flags, normalized roots and build steps. Both private builds passed
formatting, Clippy with warnings denied and all 12 tests each. Build
times alone were 36.019 s and 34.323 s. Both ELF files and the staged
copy matched byte for byte at 1,176,376 bytes. Local inspection
also checked the six separate source, registry and output roots.
Use only this release for the registered V8 experiment.

```sh
revision=316fc84f224d33fc8edf84c03d3f2379a5d0fad9
receipt_sha256=3ffbff2209a7a1d741d2d1ce6bae3a61fc6e50f47f4b89b1cdbbcb24b5088de1
approved=588a28a63cac9b3e5b0dbbf93d1a5818ab200b4495a35c108d2c145d5f5ef45d
file="$P/evidence/ft25_deadline_build.json"
python3 -B "$P/ft25/deadline_build.py" verify "$revision" "$file" "$receipt_sha256"
```

Append `"$R" first` to verify both local builds and the staged
copy. Confirm that the reported executable identity equals
`approved`. The release readback covers the monitor only. The M22
identity stays fixed. Later the launcher must separately verify both
live roles on the same real paired supervisor. Use the actual
collection checkout for the subsequent position and timing readback.
