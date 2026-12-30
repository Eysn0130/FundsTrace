# V10 · Qwen CPU review after a real first disagreement

## Question and scope

Can a change confined to Qwen reduce time or peak memory for a
source-checked 2+1 recovery without losing an answer, changing a gate
or losing a single tool result? The [earlier M18 comparison](../evidence/duels.json)
found lower CPU and peak RSS for the separately identified ik build
on a blind question followed by a different foreground chat. It
reproduced the same wrong blind answer on both visits. The
[profile sweep](../BACKENDS.md#cpu-results--direct-harness-trials)
had one launch for most settings. Neither covered the cost of two
native first judges, investigation and a verified readback together.

Use only the [existing M88 development case](../RESULTS.md#m88--one-development-disagreement-through-both-dsh-stages)
with its complete original 752-byte packet. There is one question,
repeated within this diagnostic. All six prior M88 positions had
first-judge disagreement, a source-consistent blind and final answer
and an unresolved disposition. No new prompts, labels, retrieval or
product policy. This study is separate from the public issuer and
window cases, the M22 blind series and V9. No result here can alter
them. No comparison to unseen answers and no financial qualification.

## Frozen design

The [plan](qcpu_plan.py) requires the exact committed M88 and M18
observations, [release probe](../evidence/versions.json) and
[profile sweep](../evidence/ft25_qwen_profiles.json). It verifies
the prior identities of all eight launch configurations. Hash the
canonical JSON with its newline. No model is started in these checks.

```sh
python3 -B "$P/ft25/test_qcpu_plan.py"
python3 -B "$P/ft25/qcpu_plan.py"
```

Plan SHA-256
`68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43`.
Run down the table once, then in reverse order with new processes.
Use independent, offline namespaces. No parallel trial, tuning after
first input, retry, shorter request or replacement. Retain failure
positions and partial timings. An incomplete trace earns no success.
Each model must remain on CPU. All Qwen arms use the same manifest
Q4_K_M bytes, one 32K slot, the 16K review limit, four threads, the
same Harness, no prompt caching and no image or GPU work. Preserve a
2,048 MiB guard after measured anonymous, kernel and shared memory.
Also reserve the M22 envelope, crediting only confirmed private
model pages up to the per-role allowance. Fail on insufficient room.

| Name | Qwen backend and change | Compare against |
| --- | --- | --- |
| stock | Official b12548 worker | Previous M88 for correctness and opposite visit |
| release | Official b13368 with identical flags | stock |
| ik | Previously measured ik_llama.cpp build with RAM cache disabled | stock |
| mmap | b12548, explicit mapped loading | stock |
| read | b12548, explicit read loading | mmap |
| flash | b12548, Flash Attention requested | stock |
| q8 | b12548, both KV caches Q8_0 and Flash Attention requested | flash |
| q4 | b12548, both KV caches Q4_0 and Flash Attention requested | flash |

The ik row changes an entire implementation, including its required
server arguments. Keep it a distinct backend. Its [CPU build](../ikbuild.py)
uses [a542e96c](https://github.com/ikawrakow/ik_llama.cpp/tree/a542e96c6b4cad8965abea59b962f86bd39a7645).
Compare end-to-end behavior. No kernel attribution or substitution
into an official worker identity. A requested setting is insufficient
to prove the kernel, actual allocation or precision. Neither challenger
can serve a first-model request or use an alternate confidence mapping.

## Required observations

* Check all bytes, executable identity and grants before use. Start
  with the original M22 serial Rust binary, b12548 and both typed
  first calls. Verify the input, every rival, ordered probabilities,
  choices, confidence, both existing cutpoints and zero output tokens.
  End first-worker residency before loading Qwen. Preserve raw replies
  privately and compare against the six earlier M88 outcomes.
* Use the original blind and separate budgeted investigation helpers.
  No blind tool, one source call, one delivery and a final request
  with the exhausted tool catalogue withdrawn. Never shorten history.
  Retain the unchanged 1,800 s budget, 180 s first stage, 120 s load
  limit, 360 s per review stage and 240 / 240 / 180 s physical review
  limits. Every inner limit is also bounded by the remaining outer
  clock. Start from a fresh grant and end it even on failure.
* Require exact bytes and digests of the issued requests and returned
  responses in their own attempt. Across attempts compare the original
  ID-mapped digest only after checking the live tool ID, arguments,
  result and following use. Report differing unmodified digests too.
  Compare rendered inputs, lengths, every token count, actual hits,
  complete answer digests, numeric confidence, evidence and verified
  readback. Independently reconcile each original at scale two by
  currency. No missing source, duplicate, stale callback, altered
  result, silent truncation or partial stream may count.
* Report both visits including failures. Charge preparation, startup,
  CLI launch, each role, tokenization, prompt evaluation, decode,
  tools, verified host return and cleanup. Include wall and CPU seconds,
  peak tree and anonymous RSS, maximum events, OOMs, survivors, wait
  for the first upstream content event and remaining budget. Missing
  counters remain unknown. No P95 estimate from two observations.
* Require both complete visits with unchanged first votes, rendered
  prompts, source facts, normalized requests, answer bytes and verified
  outcomes for a compatibility lead. Report even a single regression.
  A latency lead must also beat its matched control in each order on
  end-to-end wall. A memory lead must lower peak tree RSS on both visits.
  Report tradeoffs and absolute costs. Count only source-consistent,
  complete recoveries per wall minute and charge every failed offer.
  No performance claim for fragments. Keep all application defaults.
  Omit this isolated adapter to roll back. No result in this study
  confers decision authority.

## Rule for an independent foreground follow-up

Use the original M84 persistent grounded contract only if there is a
reason beyond a short benchmark to try another profile. For each lead
in either metric above, also require that it beat stock on the same
metric in **both** orders. Require complete matching historical controls
for the lead and stock and immediate cleanup of every corresponding
process. For each metric select the smallest worst-order ratio to stock,
breaking ties by table order. Resolve latency first. Deduplicate the
two selections. Keep the complete matched implementation and arguments
of each selected profile fixed. If neither passes, retain the exclusions.

If eligible, separately register an experiment with the original M22
resident path, a stock bridge, then the selected profiles in this order
and the exact reverse. Use the same independent M22 retrieval path and
official DSH host, two separate sessions, two source deliveries, eight
follow-up recalls, alternating owners, original grants and full 32K chat
budget. No prefix sharing, no request rewriting and no switch to a
different engine within a position. Measure first content separately
from tool fragments and verified host return, memory, cost per correct
turn and every refusal. Require both orders. A short comparison cannot
qualify a long interaction or change a desktop default.

## V10 adapter and software controls

[The locked Rust package](qcpu/Cargo.toml) runs as a separate Linux
child. It has no user-facing route. The trusted host must authenticate
the first pair, own the grant and verify the original readback. The
[controller](qcpu/src/lib.rs) binds one issuance to the profile, executable,
startup nonce, serial supervisor, complete question and source, both
first results, original clock and scope. Only the registered packet is
admitted by the executable. A controller never chooses a model or a
verdict. A replacement process requires a new grant.

[The process check](qcpu/src/process.rs) reads actual group, parent,
birth, executable, flags, loopback socket ownership, quota and memory.
The worker is a sibling launched by the host. Hash the executable on
attach, then verify live ownership before returning a permit or result.
The pinned host must independently authenticate the archives, model
and CLI, monitor the outer clock and close both children on failure.
The synchronous child has no independent timeout while blocked waiting
for its parent. There is no authority to issue work without that parent.

[The callback parser](qcpu/src/receipt.rs) checks every native event,
terminal, accounting and request binding against the actual bytes.
Require the complete transcript, no duplicate JSON fields, one
approved tool, matching callback and exact source delivery before the
last request. The original host and Harness parsers still apply.
Revoke, cancel, malformed frame, request overlap, late result, token
drift or missing evidence retires this controller. No retry. The
2 MiB parent pipe frame is a separate upper bound on internal records.
It changes neither a native HTTP limit nor the peer's 131,072-byte
diagnostic cap. No prefix can be substituted for a full callback.

The first local test run passed 18 Rust tests. Clippy flagged an
allocated string comparison on the source path. The final check
compares the serialized original bytes with the supplied bytes.
Formatting, all 18 tests, Clippy with warnings denied and five
[build checks](test_qcpu_build.py) then passed. The [control vectors](qcpu/tests/controller.rs)
include a scaled amount beyond binary64 integer precision, changed
source, stale issuance, mismatched profile, late dispatch, reorder,
withdrawal, pressure, duplicate fields and truncated output. These
are software checks. They establish no real-worker result.

Use the [build procedure](qcpu_build.py) from an idle prepared host.
The lock adds only the local crate to the previously pinned batch
graph. Its SHA-256 is
`da04279806846d5cfaead65c1b821fddb92b8418ccb406c15049e90c180f542d`.
The procedure requires two unused roots for all 34 source and manifest
files, all 24 registry packages and separate targets. It verifies
the prior build, toolchain, exact commands and normalized paths.
Preserve failures and live targets. Use a fresh private store to
reproduce a staged release. Set `revision` to the source commit.

```sh
set -eC
python3 -B "$P/ft25/test_qcpu_plan.py"
python3 -B "$P/ft25/test_qcpu_build.py"
script="$P/ft25/qcpu_build.py"
python3 -B "$script" inspect "$revision"
python3 -B "$script" build "$revision" "$R" first
```

## V10 verified build

Two independent offline builds at `fb432cdca4b878842e623d3c2d5ec50d2e370e25`
produced a 1,157,272-byte Linux x86-64 executable. Both files and
the separately staged copy matched SHA-256
`fcd6255e0d05991d6e1514d4d7a6d35bd54269c3d7690b3204bf6afdb4167871`.
The build step took 43.366 and 37.089 seconds in the two roots. Format,
tests and strict Clippy also passed independently. The
[release receipt](../evidence/ft25_qcpu_build.json) specifies
the source graph, lock, registry digests, target, Rust and Cargo
1.91.1, tool and linker identities, remapped virtual paths, flags,
commands, times and test counts. Timings vary between builds.
Check the binary identity separately from the receipt digest.
There is no inference credit for this check.

```sh
revision=fb432cdca4b878842e623d3c2d5ec50d2e370e25
input="$P/evidence/ft25_qcpu_build.json"
pin=0dc8b27849154642327781969eb08b374610e379dd40ccc6ea58adcecf6f6a3f
python3 -B "$P/ft25/qcpu_build.py" verify "$revision" "$input" "$pin"
```

Append `"$R" first` only with the original paired build roots and
staged executable to verify their actual local contents.

## V10 host, isolation and replay

[The host](qcpu_live.py) releases one request only after Rust returns
the matching bytes under an active permit. The first pair runs in
the original serial worker. End its processes before starting Qwen.
The CLI runs in another namespace. Only the trusted host connects
it to native responses and the read-only tool. An unresolved local
record binds both judge responses and three Qwen responses. The
[collector](qcpu_box.py) keeps private wires in separate write-once
directories. Its external guardian allows 60 seconds for process
setup and reaping beyond the unchanged 1,800 s inference clock.
There is no extra time for delivery. Failure positions still count.

[The observer](qcpu_observe.py) independently reconstructs the three
expected requests after closure, joins the actual ticket, PID, clock,
response, ordered page and next request, and checks the original
evidence again. The [public reader](qcpu_verify.py) verifies the
projection, comparisons against all six M88 histories and the
conditional foreground selection. Wall is the guardian's end-to-end
episode clock. Retain outer collection including namespace and
operator checks separately. The CLI residual includes process startup,
work between exchanges and teardown. It does not isolate serialization
time. First upstream may mean a tool fragment.

The first synthetic cost control used an M88 row without a V10
collection clock. It failed before comparison. Supplying explicit
distinct outer durations in that control tested both denominators
without changing any measured data. All 13 [host controls](test_qcpu_host.py),
five build checks and three plan checks passed. They include swapped
tool IDs, omitted results, evidence mutation, gate drift, incomplete
offers and order-sensitive selection.

Run on an idle prepared VM using a new scratch store and the collector
revision for `host`. Require the paired release above. Verify all
weights, servers, registration and Harness. [The launch probe](qcpu_probe.py)
uses the actual private mounts and guardian with no inference.
Never overwrite an occupied position. On interruption check the
boundary before any action. Do not reopen a partial position.

```sh
set -eC
umask 077
test "$(git rev-parse HEAD)" = "$host"
python3 -B "$P/ft25/test_qcpu_host.py"
python3 -B "$P/ft25/qcpu_box.py" check "$R"
python3 -B "$P/ft25/qcpu_probe.py" "$R"
python3 -B "$P/ft25/qcpu_box.py" run "$R" "$host"
python3 -B "$P/ft25/qcpu_box.py" boundary "$R" "$host"
python3 -B "$P/ft25/qcpu_observe.py" "$R" "$host" > "$R/ft25/qcpu.public"
```

## V10 first series · no completed reviews

**All 16 offers failed in the blind stage.** Retain the [complete
first series](../evidence/ft25_qcpu.json) at checksum
`2fb8f77ffa451ba368aa229dad71468f171f503f2ae0d2c6ffb315b8af266199`. Source
`7f23112d0ec2244d400a75e4a63bcdd14ab36f7e` fixed 29 input identities
with aggregate `c8611ce26939953c5083d01bca6f27ddc4578a2e08910200610e3904d32f8c0e`.
All eight mounted launch probes rejected the malformed frame, with
zero model calls during probing. The series itself closed in both
orders with no retry, partial position or survivor. Its last stamp
was `640791fc071350fa0a0fd833d4ab24fdcfe9a43eac32dd9805cafce888a748cd`.

Every offer completed the two real M22 first calls with unchanged
M88 digests, choice, confidence, tokens and disagreement. Each
then reached the registered Qwen worker. The [failure reader](qcpu_first_failure.py)
verified all 16 original local traces. Rust admitted, attached
and began blind review. The CLI host recorded four MCP setup
exchanges per position and reported `CLI failed`. There was **no
Qwen dispatch**, tool delivery or completed review. The original
host did not retain the CLI diagnostic. No root cause is established
by these observations. This is separate from a native timeout,
stream refusal, financial hold or failed model prediction.

| Profile | First / reverse wall s through failure | Both visits CPU s | Peak tree KiB | Memory maximum events |
| --- | ---: | ---: | ---: | ---: |
| stock | 44.633 / 35.247 | 156.53 | 9655912 | 0 |
| release | 38.242 / 41.635 | 160.78 | 9680656 | 0 |
| ik | 41.414 / 31.686 | 153.87 | 6977844 | 0 |
| mmap | 38.128 / 36.224 | 140.65 | 9662644 | 0 |
| read | 40.892 / 41.070 | 150.47 | 6980864 | 16189 |
| flash | 44.948 / 47.542 | 185.75 | 9653172 | 0 |
| q8 | 37.662 / 37.163 | 152.68 | 9161900 | 0 |
| q4 | 43.144 / 43.524 | 182.23 | 8904244 | 0 |

Total wall 643.154 s, outer collection 645.451 s and CPU 1282.967 s.
The read-loading positions recorded 6,992 and 9,197 maximum events,
peak anonymous memory 6,875,776 KiB. No OOM or kill. Other profiles
failed too. No causal attribution to memory. Zero verified recoveries
per minute. No cost per correct result, business verification or
measured write. There is no selection for the V11 rule on this
series. No response, parser correction or later trial can replace
these 16 results. Diagnose startup with separate controls first.

```sh
host=7f23112d0ec2244d400a75e4a63bcdd14ab36f7e
python3 -B "$P/ft25/qcpu_verify.py" "$P/evidence/ft25_qcpu.json" "$host" \
  2fb8f77ffa451ba368aa229dad71468f171f503f2ae0d2c6ffb315b8af266199
python3 -B "$P/ft25/qcpu_first_failure.py"
```

Append `"$R"` to the last command only with the 16 sealed local
positions and both original releases. Public-only verification
leaves the additional setup checks unknown.

## V10.1 · isolate the CLI handoff before a new comparison

The [startup controls](qcpu_startup.py) ran the official CLI in eight
new namespaces with the original profile, Node, gate and bootstrap
messages. No model file, native listener or tool grant was available.
The observer blocked the first valid chat before native dispatch.
The [ordered receipt](../evidence/ft25_qcpu_startup.json) has SHA-256
`21914b02112474c6b39024ad79c3cc96ebd75f8bd0cbf2ebb18b0e15744d0410`.
The four launch representations ran in the following order and reverse.

| Milliseconds passed to CLI | Reached blocked chat | Process exit before chat |
| --- | ---: | ---: |
| 359000 | 2 | 0 |
| 359000.0 | 2 | 0 |
| 359000.5 | 0 | 2 |
| 359999.0 | 2 | 0 |

Every launch completed four setup exchanges. Both fractional
milliseconds exited with code 1 and a `timeoutMs` marker. The
[profile](../../../desktop/review-runtime/profile/cordis.patch.yml#L72)
converts this input to a Number. The [existing application](../../../app/services/official_review_host.py#L500)
sends whole milliseconds. The frozen V10 host supplied a fractional
number of seconds to the [unchanged gate](../harness.py), which
multiplied by 1,000. Those traces retained neither the exact converted
value nor the CLI diagnostic. The controls reproduce a sufficient
cause at the same boundary. They cannot attribute every earlier
failure retrospectively or explain either public 1,800 s history.

### Prospective correction

Use [the registered follow-up](qcpu_clock.py), SHA-256
`2db428b83733a1b69144e28b4aa3b8dfb1d409b6460eb29927344422006a9181`
including newline. Restrict changes to passing the remaining interval
to the CLI as integer milliseconds and recording that handoff.
Use floor division on the original monotonic nanoseconds. Do not pass
through a floating-point conversion back to milliseconds. In this
environment 5,893 of the 360,000 whole milliseconds do not round trip
exactly through binary64 seconds. Fewer than 1,000,000 remaining
nanoseconds means timeout. Neither the Rust limits, physical call
limits, stage nor outer deadline may be extended. No backoff or retry.

Keep the first series, all failures, unchanged Rust binary and original
registration. Only the new host may open a separate set of 16 cold
positions, using the same workloads, original worker order and exact
comparison and eligibility tests above. Keep all scores separate.
Apply the original conditional foreground rule prospectively to the
new complete series alone. A control that reaches chat has no timing
or outcome credit. No change to prompts, semantics or permissions.

```sh
python3 -B "$P/ft25/qcpu_clock.py"
python3 -B "$P/ft25/test_qcpu_clock.py"
python3 -B "$P/ft25/qcpu_startup.py" run "$R" start1
python3 -B "$P/ft25/qcpu_startup.py" read "$R" start1
```

Only the last two commands need the staged CLI, prepared idle CPU
host and an unused private directory for collection. The four clock
checks include all allowed integer milliseconds, the submillisecond
refusal, changed receipts and the full separate registration.

## V10.1 host and parity checks

The [new entry point](qcpu_ms_live.py) records the handoff time and
passes whole milliseconds directly to the unmodified CLI process.
The [collector](qcpu_ms_box.py) compares the source of the launcher
and stage with the original functions before use. The only permitted
launch edits pass the integer, retain the original remaining seconds
for the host clock and record the two values. The outer host and
collector functions, scoring arithmetic and comparison rule must
match source text. The other score helpers are the original functions.
Neither original module is patched. A distinct schema and separate
storage bind the original failure receipt, startup controls, plan
and actual host version. All earlier binaries stay unchanged.

[The observer](qcpu_ms_observe.py) checks that each measured handoff
followed stage readiness, preceded serialization and preserved the
original remaining nanoseconds. The [public reader](qcpu_ms_verify.py)
also recomputes the whole milliseconds and both stage limits. There
were 31 focused checks including six [new controls](test_qcpu_ms.py).
Run the live startup check from an idle prepared host with the
original Rust roots. It must reach the blocked chat through the
new CLI adapter without dispatching model work. Collect only after
that check succeeds. Use unused private folders, preserve any partial,
verify all 16 stamps before readback and never pool the two series.

```sh
set -eC
umask 077
test "$(git rev-parse HEAD)" = "$host"
python3 -B "$P/ft25/test_qcpu_ms.py"
python3 -B "$P/ft25/qcpu_ms_box.py" check "$R"
python3 -B "$P/ft25/qcpu_ms_box.py" proof "$R"
python3 -B "$P/ft25/qcpu_ms_box.py" run "$R" "$host"
python3 -B "$P/ft25/qcpu_ms_box.py" boundary "$R" "$host"
python3 -B "$P/ft25/qcpu_ms_observe.py" "$R" "$host" > "$R/ft25/qcpu_ms.public"
```
