# Separate retrieval and delivery experiments

The [runtime crosswalk](INTEROP.md) covers requests, evidence delivery,
responses, revocation and build identity.

No text, tool call, lookup, vector or authorization from these tests is
available to either FT25 investigation. They use a public three-document
synthetic corpus from [M22](../workloads.py), in their own PID and network
namespaces. No knowledge promotion, financial decision or database write
is authorized. Neither experiment claims a WeKnora import or a live desktop
result. The desktop bridge and engine have additional release gates.

## Model work and vector reuse

Use the predeclared four runs and 15 request sequence in [PLAN.md](PLAN.md).
The test derives document order from edition, uses the full query instruction
only on the query side, checks actual prompt counts and reads the original
text on every citation. The control erases retained vectors. Only a valid
matrix in the same session, case, issuance, grant, source, edition, revision,
role, model and runtime may bypass model work. Nothing bypasses ranking
or citation verification. Every rebind or revocation must fail closed.
Use the M22 supervisor and M27 controller, with both binaries verified.
New names are mandatory on repeat.

```sh
for p in a1:control b1:cached b2:cached a2:control
do
    python3 -B "$P/ft25/vector_box.py" "$R" "vector_${p%:*}" "${p#*:}"
done
python3 -B "$P/ft25/vector_report.py" "$R" vector_a1 vector_b1 vector_b2 vector_a2
```

## V5 application relay boundary

Run this separate correctness experiment after the controller and mixed
comparisons. Enable no vector cache here. Use actual
[Relay](../../../app/services/knowledge/relay.py), its engine and
per-question capabilities, one serial M22 supervisor, b12548 and the
shipping Qwen3-Embedding-0.6B. Only the embedding artifact is mounted.
Production source and dependencies are read-only. Use a new source and
query grant per step and fresh relay secrets in memory. The only
positive endpoint is loopback POST `/v1/embeddings`. Each source batch has
three complete documents. Each lookup batch has three complete queries.
The host reads the exact upstream JSON once while authorized and returns
it unmodified. No generation or remote provider.

Exercise A, B, A again with a new epoch, then A with a changed source
order and a separate final revocation attempt. Reject each stale
question capability, DSH embedding call, two generation attempts,
unregistered text and read after revoke. Keep protocol denials separate
from actual model invocations. A deliberate last withdrawal between
real model completion and the first relay byte must deliver no vector
and no citation. Charge that real inference too. Recompute all three
rival ranks and source digests on each released question. Expected totals
are ten actual embedding batches, 60 denied HTTP attempts, one withheld
real query batch and 12 eligible citations. Preserve incorrect results
and all failed attempts. These are test obligations, not observations.

```sh
python3 -B "$P/ft25/relay_box.py" "$R" relay_first
"$R/ft25/venv/bin/python" -B "$P/ft25/relay_readback.py" "$R" relay_first
```

If the process fails, keep the attempt in scratch. The unchanged serial
supervisor alone remains available without this experiment. No automatic
retry, keyword substitution, grant renewal or product activation.

## Measured M27 matrix reuse · Linux CPU

The [public observation](../evidence/ft25_vectors.json) covers all four
predeclared orders. M22 supervisor `45d5ddae4a68d3425ce01b1b5a3a8c856db098af`
and M27 controller `1ca23a13bce20336ff3c7f56d62d7bd08aabb55b`.
The observer verifies every measured input file at both the recorded
checkout and M27, checks the live coordinator and supervisor identities,
then reproduces the original readback exactly. The private process records
remain outside Git. Public worker numbers are local ordinals within an arm.
No embedding array, command line, access token or local process identity
is required for independent comparison.

From the repository root, use the public [rejoin](vector_public.py)
and [stage totals](vector_costs.py). The last two lines also require
the original private local measurements and their unmodified first
`vector_report.py` output as `$R/ft25/vectors.json`.

```sh
packet="$P/evidence/ft25_vectors.json"
python3 -B "$P/ft25/vector_public.py" verify "$packet"
python3 -B "$P/ft25/vector_costs.py" "$packet"
python3 -B "$P/ft25/vector_report.py" "$R" vector_a1 vector_b1 vector_b2 vector_a2 |
  cmp - "$R/ft25/vectors.json"
python3 -B "$P/ft25/vector_public.py" "$R" | cmp - "$packet"
```

A batch comprises one three-document matrix and one three-question
matrix, full ranking and a fresh source read for each citation.
A hit reuses exactly one matrix. The two simultaneously authorized
sessions have disjoint entries by binding. Returning to a still-live
session can hit. Rebinding the same session, changing case or edition,
reissuing permission or evicting under pressure forces fresh work.
The explicit pressure signal is synthetic. Real cgroup counters are
separate. The operating system's file cache is uncontrolled.

| Endpoint | No retention | Exact matrix reuse |
| --- | ---: | ---: |
| Correct batches / submitted | 30 / 30 | 30 / 30 |
| Exact citations / questions | 90 / 90 | 90 / 90 |
| Native calls / matrix hits | 60 / 0 | 28 / 32 |
| Native input tokens | 4140 | 1932 |
| Turns with two hits / two misses | 0 / 30 | 16 / 14 |
| Batch P50 / P95, ms | 21070.933 / 21210.636 | 5.545 / 21263.341 |
| Warm P50 / P95, ms | 21072.073 / 21210.636 | 4.799 / 21263.341 |
| Warm misses P50 / P95, ms | 21072.073 / 21210.636 | 21065.251 / 22409.445 |
| Source queue total, s | 560.221 | 239.942 |
| Query queue total, s | 0.002 | 0.001 |
| Model HTTP total, s | 31.203 | 15.752 |
| Verify / load total, s | 2.170 / 7.997 | 2.556 / 7.250 |
| Other wall time, s | 2.147 | 1.516 |
| Overall wall time, s | 603.741 | 267.017 |
| CPU total / per correct batch, s | 137.847 / 4.595 | 75.951 / 2.532 |
| Correct batches / min | 2.9814 | 6.7411 |
| Correct citations / min | 8.9442 | 20.2234 |
| Peak sampled tree, KiB | 1653956 | 1654048 |
| Worker starts / pressure max / OOM / survivors | 2 / 0 / 0 / 0 | 2 / 0 / 0 / 0 |

Individual first-batch times in execution order were 6.680, 6.668,
5.425 and 5.833 seconds. Arm wall times were 302.469, 133.485, 133.532
and 301.272 seconds respectively. One embedding worker per arm. All
30 matrix positions per arm match across all four arms. This includes
60 direct control versus cache matrix comparisons, pairing each
control order with its corresponding cache order. All rankings
including both nonwinning documents match. Exactly the eight prescribed
indices in each cache arm hit twice. Hits alone took 3.776 / 29.220 ms
at P50 / P95. No timeout, stale hit or dropped query was observed.

The [foreground hold](../src/main.rs#L531) blocks background dispatch
for 20 seconds after a lookup. The serial driver sends the next index
immediately after completing that lookup. Avoiding 16 such waits accounts
for 320.280 of 336.724 seconds of observed wall difference (95.1%).
Queue time is measured. The precise attribution within each wait is
inferred from the dispatcher and the absence of competing trial work.
The [driver](retrieve_v2.py) does not bypass the hold. The [reader](vector_report.py)
counts the first batch as cold. Wall throughput includes starts and shutdown.
P50 and P95 use nearest rank. Overall P95 increased 52.705 ms and the
miss tail remains expensive. A small repeated corpus cannot establish
a general speedup or a tail guarantee.

On this sequence, 2.26 times the citation throughput and 44.9% lower
CPU seconds per correct batch justify further opt-in testing of exact
matrix retention. Keep the default serial path and discard the
volatile store on rollback or invalidation. A fresh request needs a
current grant and a fresh source read. No review, knowledge promotion,
application write or cost per financially settled task was measured.

## Reading existing evidence with the optional boundary

Use [the Rust handoff](INTEROP.md#optional-rust-retrieval-boundary) and
[public controls](INTEROP.md#independent-public-controls) before consuming
a reference. Negotiate on both sides. Recheck the live binding, source,
exact bytes and independent digest at use. A retry replaces the ticket,
and issuer withdrawal invalidates the binding. Persist only denial history
for cold reopen. No business permission, verdict or trusted citation
can be acquired through a vector hit, matching digest or terminal reply.
This adapter is separate from M27 and the unchanged V5 relay.

## Separate Linux Lite engine exercise

This is an optional CPU-only test of the real index, cold open and
read-only MCP boundary. Run it after the registered mixed, placement
and relay trials, without concurrent inference or a running business
instance. It cannot alter either investigation, DSH prompts or any
reader’s authority. No candidate may publish or promote knowledge.
Do not treat source preparation, the relay test, vector similarity or
a successful server start as a completed import.

### Reproducible dependencies

Use the [shipping lock](../../../scripts/knowledge/upstream.json) at
`bdb6ea4567e3e54f00f3291c40e76a43e4cfded3`. Its SHA-256 is
`b3bfe9fae9fb980e434a248e0a5103fd891a0f31784d0bab3eebcf28c731ff45`.
The [source verifier](../kb_stage.py) checks the official
[Lite commit](https://github.com/Tencent/WeKnora/commit/71c32af9273482e0dad013d0e3bea2f4d719516c)
and [Go release list](https://go.dev/dl/?mode=json&include=all).
The verified Git tree `8734dcc11e13e4dc963f621cabe3543ce24c46cb`
has 467 directories below the root and 6,441 blobs totalling
178,506,871 bytes. The Linux amd64 Go 1.26.12 archive is 67,114,759
bytes with SHA-256
`625e6b3f7170876645a980a9c5813c1bba8b3182ba2d06f002b8dcbb599b9f1f`.
Initial checks used cached official metadata only. Nine local tests
cover paths, archive bounds, source decisions, module identities and
an inert runtime layout. They do not execute a model or the engine.

Use private scratch outside Git. Maintain a 7 GiB initial build disk
reserve, 4 GiB minimum during compilation and a 16 GiB memory envelope.
The initial anonymous plus kernel charge must be below 4 GiB. The
[driver](../kb_build.py) limits Go to two jobs with a 1,800 MiB soft
heap limit. Sampling every half-second cannot exclude transient peaks.
No telemetry, alternate Go toolchain, Git dependency fetch or dynamic
license exception is allowed. Only source retrieval and the exact
locked dependency listing use the network. Builds use separate
network namespaces and the existing build script's module and license
checks. Preserve any rejected or partial step. Never reuse an attempt
label or an output file.

```sh
set -eC
mkdir -p "$R/kb"
export TMPDIR="$R/kb"
python3 -B -m unittest discover -s "$P" -p test_kb_stage.py
python3 -B "$P/kb_stage.py" "$R/kb" metadata
python3 -B "$P/kb_stage.py" "$R/kb" sources > "$R/kb/sources1.json"
python3 -B "$P/kb_build.py" "$R/kb" fetch fetch1 > "$R/kb/fetch1.json"
python3 -B "$P/kb_build.py" "$R/kb" build build1 > "$R/kb/build1.json"
```

Require every status to pass before use. Verify each Git blob, notice,
license, overlay, Go file, module sum and the linked license report.
Use the original Lite entry point, edition, tag, commit, registry flag,
`sqlite_fts5` and CGO on Linux amd64. Use the pinned sqlite module
header via a fixed read-only include mount. Recheck the complete Linux
runtime tree before and after use. No binary, license bundle, module
cache, private edition, raw log or local path belongs in a public
receipt. Keep the Windows and desktop delivery gates separate.

### Integration observation

Use synthetic public source material only. Limit the server and relay
to a fresh local network namespace with loopback. Mount one verified
embedding model and no generator for the index-only path. Require the
unmodified application to validate the original files, chunks, cold
database and scoped MCP tools. Report real calls separately from
protocol denials, worker starts, queue and engine waiting time. A
failed lookup, stale grant, changed edition, duplicate source or
partial read yields no citation. The application retains its own
limits, retries and cold verification. Keep trial storage private
and ephemeral. Use no published business head or existing user data.

### Native readback contract

The separately versioned [driver](lite_trial.py),
[grant guard](kb_guard.py), [launcher](lite_box.py) and
[verifier](lite_readback.py) use M22's published three-document
[synthetic corpus](../workloads.py) and its three questions. The
ordered filenames and material have SHA-256
`0e2b852cd0ca31f3990489051312cb1b406241c03df4a57ccf8b8ca4e5dc4717`.
These are unrelated to any business fixtures. Use the exact app tree
at the original base, Qwen3-Embedding-0.6B, b12548, the M22 serial
supervisor and no generator. Run from the repository root, only after
a successful private build and review of the path-free build receipt.
Its bytes must equal the private verified manifest. Never substitute a
local identity for another build.

```sh
set -eC
ref="$P/evidence/ft25_lite_build.json"
approval=$(sha256sum "$ref" | cut -d' ' -f1)
python3 -B "$P/ft25/lite_box.py" "$R" build1 "$approval" lite_first
python3 -B "$P/ft25/lite_readback.py" "$R" lite_first > "$R/ft25/lite_first.json"
```

Use an empty ephemeral data root inside the test namespace. Keep
`index_only=True` and `publish=False` on the original application import.
Verify the unchanged head, separate import and question grants, at most
600 s for the index grant, 180 s for each MCP request and the 1,800 s
outer limit. Verify the three physical originals, three chunks, four
read-only MCP tools, duplicate-source refusal, cold reopen and exact
readback after each search. Require one embedding response per query
and coverage of every document in input order. No model or tool may
receive another grant's remaining input. Preserve the relay body
digest separately from the canonical worker request. A scalar input
may become a one-item array. Only a declared float encoding can be
represented by the worker's existing float result.

Retain all three source counts per search. A copy of the question
alone cannot establish evidence. Multiple returns of the same source
are ambiguous. Full-text presence does not establish rank, a generated
citation, or semantic verification. An incomplete trial stays private
with a separate failure reason. Initial tests are mutations only. They
cover text changes, grant withdrawal, repeated calls, reordered or
partial readback, changed chunks, model identity and denial of an
unoffered operation. Wait for the verified engine build for real results.

### V5 public readback procedure

The [public reader](relay_public.py) consumes a completed original V5
observer result. It launches no model. Its operating scope is the M31
`relay_first` position at `86a5bc5096dfd14b0c8f2bbf7f999e822e231e01`.
Preserve the private observer, including its original worker identities.
Validate actual worker generations and process births before publishing
ordinals. Compare the unmodified registered source, then check every
native digest, source edition, response, negative status and rival
ordering. An intentionally revoked query still has a real model time
and response digest. Its `delivered` field must be null and both ranking
and citation arrays must be empty.

Run the following once after the box step, from the repository root.
The import path is required when invoking the script directly. It is
independent of the model process's own private namespace. The first
standalone test invocation lacked this path. The next loaded without
running the tests until a direct entry point was added. All four
projection tests subsequently passed. These are protocol checks only.

```sh
set -eC
export PYTHONPATH=.
py="$R/ft25/venv/bin/python"
"$py" -B "$P/ft25/relay_readback.py" "$R" relay_first > "$R/ft25/relay_first.json"
"$py" -B "$P/ft25/relay_public.py" "$R" relay_first > "$R/ft25/relay_release.json"
"$py" -B "$P/ft25/relay_public.py" verify "$R/ft25/relay_release.json"
```

Treat source indexing, a retrieval grant, first response delivery,
independent rank checking and business disposition as different
observations. This protocol never promotes a search result. A novel
position, different worker or changed producer requires its own review.

## V6 opt-in CPU lookup comparison

This is a separate public development test after the registered DSH,
mixed, placement, relay and M22 campaigns. M13 already established that
the short public material can run in batches. M41 established a large
queue contribution on exact repeats. The open question here is whether
a Rust adapter can serve new, already authorized search inputs more
efficiently, with all rivals and exact row-to-request provenance,
without caching query results or repeatedly charging the index hold.

### Frozen inputs and controls

Use [query_plan.py](query_plan.py) and [its checks](test_query_plan.py).
Use the existing public M22 documents and instruction prefix. Make 75
distinct synthetic queries, three per group, with exactly one independent
source per query. Each contains a unique source noun. The expected
order from the generating permutation must agree with independently
matching that noun to the source before dispatch. The runtime receives
no answer key and must never assign a rank or decide a verdict. These
are disclosed development controls. They grant no blind, financial or
business verification credit.

| Fixed input | SHA-256 |
| --- | --- |
| M22 public source list | `403d201fef95f490c12f67da8f381da026946bcb462379a2c09a7653524942bf` |
| Initial index request | `63d097ab0d4b6b1d3eb479f977ba338630368d6cd115528f86f7a3fd0344e56c` |
| Ordered query groups | `84060794f667328c55b805b6a85730c0bfcad5038d164d59a8ba593daee7bceb` |
| Independent source references | `283cd8e6ed8155bdeb4d983b39e41e6e8f63bde764803aefbec9f980bd92b1e1` |

```sh
python3 -B "$P/ft25/query_plan.py"
python3 -B "$P/ft25/test_query_plan.py"
```

One process-cold trial per position. Use the M22 serial release,
verified b12548 CPU, four threads, one slot and the same manifest
embedding model. Prepare the same fresh source index once per arm in
the index lane. Keep it only for that one live registration. No other
source, grant, edition or case may access it. Keep the foreground
quiet-period rule unchanged. Charge all launches, verification, index
work, lookups, invalidations, denial and cleanup. Only the packing of
three already pending lookup inputs varies.

| Position | Native lookup calls per group | Positive group order | Withdrawal |
| --- | ---: | --- | --- |
| single_ab | 3 | 1 to 24 | 25 |
| packed_ab | 1 | 1 to 24 | 25 |
| packed_ba | 1 | 24 to 1 | 25 |
| single_ba | 3 | 24 to 1 | 25 |

Bind every group to its ordered full input, current case, session,
permission, issuance, revision, source, role, model, runtime and
worker. Input packing is allowed only inside a single lookup grant,
with an unchanged worker and a shared deadline. Never mix roles,
users, grants or sessions. Use the original 240 s group limit including
all dispatches and the existing 2,048-token native preflight. Any
interruption denies that group. No partial release or hidden retry.
Withdraw group 25 after actual inference and before any vector release
in each arm. Count its cost, three withheld queries and no citations.
Use independent original reads for all released results.

Report both orders, full process wall seconds, CPU seconds, native
counts and token usage, worker starts, queue and readback time, RSS
and cgroup events. Report nearest-rank P50 and P95 group latency over
the 48 positive offers per mode and preserve every failure. Give
correct citations per total wall minute and CPU seconds per correct
citation. Compare every vector's exact bytes and counts with the
matched control, every rank including both losing sources and each
released citation. Require 144 complete positive citations per mode,
six withheld and zero stale releases. Drift, missed evidence,
timing failures, wrong sources or an altered negative case block
qualification. Do not select a different corpus if a run fails.
Retain the serial reference and discard all transient state on rollback.

### V6 implementation and readback contract

The [Rust controller](batch/src/lib.rs) accepts only a three-input group
whose complete order was bound to the caller before dispatch. It emits
one request at a time. The reference uses three singleton requests.
The packed arm issues one native array. The original M22 worker still
tokenizes every input and enforces the total. A byte precheck cannot
override a tokenizer refusal. The pinned model, b12548 CPU flags, slot,
memory guard, scheduler and index priority remain unchanged.

The [private child](batch/src/main.rs) checks its own bytes, one current
process generation, the serial uncached supervisor, its actual adapter
and the model process under the same test parent. M22 verifies the
loopback listener around native calls. Both source and query scopes
enter the registration, including their separate sessions. Its
permission digest binds the source bytes, source response, ordered
groups, role, issuance, expiry, controller boot, runtime, model,
worker and executable hashes. It carries no user authority. The
maximum registration lifetime is 300 seconds. Every group also has
one 240-second budget across all of its dispatches. Bad responses
invalidate the current group. Revocation drops pending proofs.
Reopening requires a fresh registration. Receipts contain no
retrieval or business verdict cache.

The [runner](lookup_box.py) mounts the fixed adapter, host, model,
server, manifest, documents and questions in a private Linux namespace.
It excludes the generator, scoring procedure and oracle. The
[host](lookup_v6.py) retains vectors only in memory for authorized work.
The source index lasts for one arm. Before release the host and Rust
both check each lexical vector digest and the worker budget. The host
compares cosine ranks with distances on normalized rows, rejects ties,
rereads all originals and withholds group 25 before ranking. It records
only counts and digests of withdrawn queries. The [reader](lookup_readback.py)
separately verifies dispatch and source coverage, grant scope, exact
rank permutations, independent citations, physical process continuity,
costs and withdrawal. It compares the two modes within each direction
and repeated modes across directions. A different losing order, token
count or vector byte is retained as drift even if every top hit agrees.

The initial offline lock SHA-256 is
`3700de99fd9c8b4a9ac85255200d04ef20a7de6f97cbf17819266d518b237461`.
Only the local package name differs from the interoperability lock.
The [input](test_lookup_v6.py) and [readback](test_lookup_readback.py)
controls passed 13 synthetic checks. These include changed caller,
duplicates, ordering, late and overlapping work, ambiguous ranks,
a changed winner, a changed losing rank, altered coordinates and
revocation. At this source checkpoint Rust compilation and live
coverage remain pending behind the ordered CPU trials. No timing,
qualification or calibration claim follows from these tests.

Use the isolated Rust 1.91.1 Linux toolchain, an empty private target
and one build job while no model trial is active.

```sh
export CARGO_BUILD_JOBS=1 CARGO_TARGET_DIR="$R/ft25/batch-target-1"
m="$P/ft25/batch/Cargo.toml"
cargo fmt --manifest-path "$m" --check
cargo test --locked --offline --release --manifest-path "$m"
cargo clippy --locked --offline --release --manifest-path "$m" --all-targets -- -D warnings
cargo build --locked --offline --release --manifest-path "$m"
sha256sum "$CARGO_TARGET_DIR/release/ft25-batch"
python3 -B "$P/ft25/test_lookup_v6.py"
python3 -B "$P/ft25/test_lookup_readback.py"
```

Before live use, freeze the approved release digest, confirm an
independent clean build and record the capture revision. Keep that
revision and the measured binary unchanged through all four positions.
On failure preserve the directory and stop the series. No retry,
alternate data, release of a partial group or model switch is allowed.
To roll back, omit the new controller and use the original source
reader and serial scheduler with fresh leases.

## V7 · preserving interactive capacity

The [saturated queue control](INTAKE.md) tests the M22 boundary between
a producer with pending index work and the existing scheduler. It uses
the original complete six-item batch on both paths and charges all
producer waiting to the original arrival. The schedule is fixed in
advance. Run this separate experiment only after V6. The planned
one-outstanding-batch-per-owner limit is opt-in. No implementation,
result, performance or promotion follows from this commitment alone.

## V5 · actual CPU relay results

[Public relay observation](../evidence/ft25_relay.json) SHA-256
`aaa1a6771665c1a3db233e37ba32845a2a172313fe81e73e0049049b78d47d69`.
M31 sources at `86a5bc5096dfd14b0c8f2bbf7f999e822e231e01`, capture
checkout `7bedf6e36f7051146fe3e671551367242c12b5f6`. M22 serial,
one b12548 CPU embedding worker, four threads, one 8,192-token slot,
no reload. Verification took 1.964 s, load 4.323 s. The private
reader checked live worker provenance before ordinal projection.

Ten real batches ran in ten distinct scopes, 30 inputs and 690 prompt
tokens. No vector cache. Each authorized retrieval produced the
expected citation, 12 of 12 or 7.394 per wall minute including all
negative tests. The rank of **every** rival agreed after translating
the fourth step's source order back to the first edition. The ten
requests have only three distinct body digests. An identical query
and identical model response also occurred in the final withdrawn
leg. A body hash cannot authorize release. After 590.883 ms of real
native work, that leg returned 502 with no delivered vector, rank or
citation. It remains in the measured totals.

Separately, the deliberately unauthorized or invalid calls returned
ten 401, twenty 403, ten 404 and twenty 502 statuses. Eight focused
relay tests passed. No outstanding request, surviving process, OOM,
business verification, publication or promotion.

| Measured interval | n | Nearest-rank P50 ms | Maximum ms | Sum ms |
| --- | ---: | ---: | ---: | ---: |
| All queue waits | 10 | 0.180 | 20,002.227 | 78,479.638 |
| Index queue after a lookup | 4 | 19,488.086 | 20,002.227 | 78,478.739 |
| Lookup queue | 5 | 0.147 | 0.281 | 0.849 |
| Native model | 10 | 674.408 | 850.761 | 6,818.004 |
| Relay response including wait | 10 | 871.120 | 20,832.992 | 92,188.287 |

The rows overlap. Wall 97.381 s, CPU 34.888 s, sampled tree peak
1,663,992 KiB, three major faults. No P95 estimate at these sample
sizes. Four source batches arrived after foreground lookups. Their
waits were consistent with the unchanged [20-second grace](../src/main.rs#L531)
and [priority queue](../src/scheduler.rs#L212). Do not remove the
grace or subtract it from throughput. V5 measures a specific sequence
of grants with the application relay. It does not compare engines.

```sh
PYTHONPATH=. "$R/ft25/venv/bin/python" -B "$P/ft25/relay_public.py" verify "$P/evidence/ft25_relay.json"
python3 -B "$P/ft25/relay_cost.py" | sha256sum
```

[Offline cost readback](relay_cost.py), SHA-256 including newline
`aed6b225ac15e46f03c7760feeefc42802a8ef8f2f97ed50236b07a5675293f8`.
This checks the pinned observation and all recorded rival orders.
It cannot regenerate private model vectors.

## Linux Lite · module graph preparation

Verified the original 120,756,924-byte source archive, SHA-256
`1fc899e8388e905bbcbbeb5902ffadf1377aa3e23765c1b1a151bb02515b33a9`,
all 6,441 blobs, toolchain and overlays. Fetch attempt 1 completed
the locked package listing and its offline repeat. The original
offline `go mod verify` then failed with module lookup disabled.
The omitted metadata belonged to an indirect requirement. The Go
1.26.12 verifier loads the module graph before checking module ZIPs.
The earlier package listing covered a smaller dependency set.

[Graph preparation](../kb_graph.py) requests only `go mod graph`
from the locked sources using the official module proxy, with VCS
and toolchain downloads disabled. The second pass has a private
network and no proxy. Require byte equality, original source and
lock hashes, then repeat the original offline module and license
checks. Keep the first failure. Run between the original fetch
attempt and the next build. Use separate unused labels.

```sh
python3 -B "$P/test_kb_graph.py"
python3 -B "$P/kb_graph.py" "$R/kb" graph1
```

## V6 build authorization for the isolated trial

The [two clean builds](../DSH_RUNTIME.md#independently-reproduced-lookup-and-policy-binaries)
of the frozen M53 lookup controller passed local independent readback.
[Record](../evidence/ft25_batch_build.json) SHA-256
`e2e0dcbd532fb21090eada02ad35a0c4fac48df86321aec28d9a169b67afdbc7`.
Use only the staged executable with SHA-256
`1c46e3e055b854f1540963ee9fe2f84775d85984384a89d6cf272c4ffae33765`
for the V6 procedure. Keep the M22 control unchanged.

The separate Linux Lite graph check matched all 47,578 ordered
edges in 3,916,621 bytes, SHA-256
`b6985fc2851cfe6efb64cde48386b45f91b3fc4acba674ba12d9b7f13ef595a2`.
The next build passed the unchanged offline package and module
verification. This does not yet establish a usable knowledge engine.

## Linux Lite · verified offline build

Use the [approved build receipt](../evidence/ft25_lite_build.json),
SHA-256 `0cab0ee1871072a8968a0b4ad1c3e79aaea9c69b12095791578d98b0e78a1fb5`.
The first fetch and first build each failed once. After the graph
step documented above, the first build passed the offline module
checks. The 4 GiB free-space guard stopped it during linking. No
binary was approved. The failure records remain separate.

The second attempt used the same sources, verified toolchain,
overlay, locked graph, flags, deadline and resource limits. Only
compiler scratch was reclaimed. The temporary objects and failed
link outputs were checked against a lossless archive or identical
cache records first. No source, dependency, prior candidate or
model was removed. The compiler reused part of its local cache.
The second build started with 7,582 MiB free. Its compile step took
174.119 s, sampled at most 4,143 MiB of anonymous plus kernel charge
and retained at least 5,205 MiB free. These times do not represent
a clean build or an inference speedup.

| Verified object | Result |
| --- | --- |
| Package graph | 306 modules including the root |
| Linked modules with verified checksums and licenses | 305 |
| Linux amd64 Lite executable | 284,234,320 bytes |
| Executable SHA-256 | `2cd6e70502e03ee63df00a86c03fa93878893983535e642c83744e5202c5dbc8` |
| Staged read-only engine tree | 416 files, 298,558,943 bytes |
| Tree SHA-256 | `18e8cedbf361149e1a2e79dc9e81494e0459838ef1048bde8670140d64195bdd` |

An independent local pass checked the offline listing, checksum
and license records, original lock and source metadata, SQLite
header, executable bytes and staged runtime. All nine focused
grant and readback tests passed. Only the verified build receipt
is public. The retained build label is `build2`. Reproduce the
build in an unused private store and keep each attempt separate.
If a new result differs, require its own reviewed approval.

```sh
set -eC
python3 -B "$P/kb_build.py" "$R/kb" build build2 > "$R/kb/build2.json"
ref="$P/evidence/ft25_lite_build.json"
approval=0cab0ee1871072a8968a0b4ad1c3e79aaea9c69b12095791578d98b0e78a1fb5
cmp "$ref" "$R/kb/audit-build2/verified"
test "$(sha256sum "$ref" | cut -d' ' -f1)" = "$approval"
python3 -B "$P/ft25/lite_box.py" "$R" build2 "$approval" lite_first
PYTHONPATH=. "$R/ft25/venv/bin/python" -B "$P/ft25/lite_readback.py" "$R" lite_first > "$R/ft25/lite_first.json"
```

Skip the build command on the retained store. Recheck the private
engine directory against the committed receipt before launch.
A verified executable confers no retrieval or publication authority.

## Linux Lite · first import refusal and native title follow-up

The original `lite_first` observation at
`d77c75b66b115dfcf7879836f5e57104b7be5469` used the approved build.
It stopped at the first document after 20 denied boundary calls in
one index grant. The application classified the document failure as
`unknown`. The original observer recorded no verified inference or
delivered rows. Wall 46.321 s, CPU 4.147 s, sampled process tree
342,988 KiB. Both exits were 1. No surviving process, OOM kill or
change to the executable or runtime tree. Keep the private failure.
It lacks the input representation and does not identify which
predicate rejected the first call. No import or lookup credit.

The pinned upstream [file importer](https://github.com/Tencent/WeKnora/blob/71c32af9273482e0dad013d0e3bea2f4d719516c/internal/application/service/knowledge_create.go#L185)
sets the title to the validated filename. Its
[index constructor](https://github.com/Tencent/WeKnora/blob/71c32af9273482e0dad013d0e3bea2f4d719516c/internal/application/service/knowledge_index_content.go#L12-L21)
prepends a nonempty title and one line feed to the
[chunk input](https://github.com/Tencent/WeKnora/blob/71c32af9273482e0dad013d0e3bea2f4d719516c/internal/types/chunk.go#L225-L234).
The [application carrier](../../../app/services/knowledge/materials.py#L229)
leaves the three small plain-text originals and filenames intact.
Test this specific representation in a new `ft25-lite-read/2` position.

The [new guard](title_guard.py) expects exactly the three ordered
filename, line feed and full text sequences of 85, 79 and 80 UTF-8
bytes. Their list has SHA-256
`2c15bfd234af99065832016178cd14704d60e12fdb1d710ee2c91a5341fc9134`.
No trimming, extra prompt, new clause, grant extension or fallback.
The original grant covers the same filenames and unmodified documents.
An unexpected carrier is refused. Only counts and sizes are recorded
for shape diagnostics. No foreign text is saved.

Keep the original [trial body](lite_trial.py), [separate launch](lite_title_box.py),
[versioned runner](lite_title_trial.py), [reader](lite_title_readback.py)
and [checks](test_lite_title.py) bound separately. Fourteen synthetic
checks passed. They include a verbatim comparison of the two application
sequences and the original reader's refusal of a titled model request.
The title check applies to the index only. Every query still passes
through the original reader. Original source, chunk, authority, tool,
deadline, cold reopen and no-publication checks remain in effect.

```sh
set -eC
export PYTHONPATH=.
py="$R/ft25/venv/bin/python"
"$py" -B -m unittest discover -s "$P/ft25" -p 'test_lite*.py'
"$py" -B -m unittest discover -s "$P/ft25" -p 'test_kb_guard.py'
approval=0cab0ee1871072a8968a0b4ad1c3e79aaea9c69b12095791578d98b0e78a1fb5
python3 -B "$P/ft25/lite_title_box.py" "$R" build2 "$approval" lite_title2
"$py" -B "$P/ft25/lite_title_readback.py" "$R" lite_title2 > "$R/ft25/lite_title2.json"
```

## Linux Lite · observed titled import and cold readback

[Closed v2 observation](../evidence/ft25_lite_title.json) at
`b2d91a6878981101100bf375c2b851bf15489be3`. Run the preceding
commands once in fresh isolated scratch. With the original private
receipts, the same reader reproduces this file byte for byte.

```sh
"$py" -B "$P/ft25/lite_title_readback.py" "$R" lite_title2 |
  cmp - "$P/evidence/ft25_lite_title.json"
```

The old reader refused the actual index span at the input transformation
check. The title-aware reader verified all three ordered native inputs.
This supports the title diagnosis without attributing an unobserved
cause to the v1 failure. The original queries and grants were unchanged.
The Rust dispatch used one local b12548 worker, four threads and one
slot. Verification took 1.722 s and load 5.801 s. Three index calls
used 25, 24 and 24 tokens. Three searches used 9, 7 and 7 tokens.
Six observed deliveries, no replay, no extra calls and no publication.
Duplicate import was denied. The full originals and chunk digests matched
after cold reopen and after each MCP search.

| Linux CPU observation | Result |
|---|---:|
| Import including application preparation, s | 28.526 |
| Cold reopen through source verification, s | 1.288 |
| Three search durations, ms | 117.07, 91.56, 90.20 |
| Whole trial wall / CPU, s | 31.089 / 18.949 |
| Sampled tree peak, KiB | 1,977,908 |
| OOM / survivors | 0 / 0 |

Each search returned two occurrences of **each** source across
the MCP text bodies. The target appeared in 3/3 and 0/3 satisfy
the registered uniqueness check. Text counts alone cannot establish
duplicate records or explain the carrier. Retain all three ambiguous
results, no inferred rank or automatic adoption. No business verification.
A different Linux importer or client must requalify separately.

## V6 · measured lookup packing

The [four-arm receipt](../evidence/ft25_cohorts.json) covers the
registered CPU order. Both modes answered **144 of 144** eligible
lookups correctly and withheld all six withdrawn queries after native
return. Per order, all 75 vector hashes, input hashes and token counts
matched, as did the three source vectors, all 72 released full rankings,
all 72 citations and the denial. The reverse-order self comparisons
also matched. Each arm started one worker. No timeout, stale release,
survivor or memory limit event. There is no financial write measurement.

| Position | Full wall s | Setup s | 24 positive groups s | Withdrawn group s | Child CPU s |
|---|---:|---:|---:|---:|---:|
| single_ab | 26.222 | 8.160 | 17.226 | 0.711 | 80.231 |
| packed_ab | 20.520 | 2.876 | 16.812 | 0.691 | 72.724 |
| packed_ba | 20.183 | 2.746 | 16.655 | 0.661 | 71.643 |
| single_ba | 20.428 | 2.825 | 16.736 | 0.707 | 72.232 |

| Measure over both visits | Single | Packed |
|---|---:|---:|
| Calls including source index | 152 | 52 |
| Input tokens | 4576 | 4576 |
| Positive group P50 / P95 ms, 48 per mode | 705.351 / 762.576 | 690.915 / 747.220 |
| Queue / preflight / native s | 0.012 / 0.495 / 34.997 | 0.006 / 0.475 / 34.702 |
| Verification / load / readback s | 2.952 / 6.902 / 0.104 | 2.000 / 2.464 / 0.100 |
| Full wall s / peak tree KiB | 46.650 / 1653016 | 40.703 / 1654204 |
| Correct citations per full wall minute | 185.210 | 212.268 |
| Child CPU s per correct citation | 1.0588 | 1.0025 |

Packing was faster for 20 of 24 positive groups forward and 13 of 24
in reverse. Their combined times fell by 414.371 ms and 80.946 ms,
respectively. The apparent 14.6% wall-rate gain includes a large cold
imbalance. Setup accounts for 5.363 of the 5.946 seconds saved. The
first single process alone spent 5.619 s loading. File cache state was
uncontrolled. Preserve single lookup as fallback. Treat this as support
for an opt-in batch of three already pending inputs within one current
grant. There is no evidence that delaying an interactive arrival to
accumulate a group helps.

### Reproduce the observation

Use the original checkout below, the M69 build check above and a new
empty trial store. On any failure retain the position and stop. Use
only the last command for public readback with the checked-in receipt.

```sh
set -eC
revision=3bb37b5d17e33e6ab9a45a139f762799cb7f0f2d
binary=1c46e3e055b854f1540963ee9fe2f84775d85984384a89d6cf272c4ffae33765
expected=11e1752d41fa6cd11e290c006f6ad08a704f66d4e0425c41923bb593c7236993
for name in single_ab packed_ab packed_ba single_ba
do
  python3 -B "$P/ft25/lookup_box.py" "$R" "$name" "$binary"
done
python3 -B "$P/ft25/lookup_readback.py" publish "$R" "$revision" "$binary" > "$R/ft25/cohorts.public"
file="$P/evidence/ft25_cohorts.json"
python3 -B "$P/ft25/lookup_readback.py" verify "$file" "$revision" "$binary" "$expected"
```

Seventeen input and publication tests passed. The verified summary
including its newline hashes to
`edacac6c0f71b9ad78198b9a0832a0b323dfab8774d9efe56a7d86de89cd3cfa`.
The public reader checks the original input schedule, worker profile,
coverage, costs and digests. Only the private reader can verify actual
vector bytes and source re-reads against the captured measurements.
