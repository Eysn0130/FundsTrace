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
