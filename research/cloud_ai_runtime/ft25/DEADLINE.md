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
