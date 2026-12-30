# Isolated Linux CPU lab

This checkout contains an opt-in standalone Rust binary and library. Production
imports nothing here. Use an isolated Linux VM, a synthetic trusted host,
bubblewrap with user and network namespaces, cgroup v2 with known limits,
at least four available CPU cores and 16 GiB memory, and private scratch space
outside Git. The measured machine had 4 cores of quota, 5 logical CPUs, 1 NUMA
node and a 16 GiB limit. Deny unknown or reduced resources. Set an absolute
scratch path in `R`. No default path is inferred from a customer profile.

## Setup

Run at the root of the dedicated checkout. Keep the Cargo target and package
cache external. The lab used Rust 1.91.1, Python 3.12.14 for the drivers, the
reviewed Python 3.11 environment for installation and Node 24.22.3. Check
[license and revision references](BACKENDS.md) before use. No binaries or
weight redistribution is included. The isolated CLI staging step needs
the official Linux x64 Node directory at `$R/node-v24.22.3-linux-x64`.
Verify its distribution and binary against the desktop pin. Only installation
uses the cloud npm proxy, via a disposable copy of the reviewed installer.
This Linux harness is outside the signed Windows and macOS official host set.

```sh
P=research/cloud_ai_runtime
export CARGO_TARGET_DIR="$R/target" CARGO_HOME="$R/cargo" TMPDIR="$R"
python3 -B "$P/stage.py" "$R"
python3 -B "$P/stage_server.py" "$R" b12548
python3.11 -B "$P/stage_dsh.py" "$R"
cargo test --locked --release --manifest-path "$P/Cargo.toml"
cargo build --locked --release --manifest-path "$P/Cargo.toml"
python3 -B -m unittest discover -s "$P"
```

Use a new experiment directory. Collection uses exclusive creation. Preserve
failed files and give any new attempt its own name. Never run two measurements
side by side. The two independent first workers in paired mode belong to one
measurement. The initial direct control and development seed predate the
supervisor. Version-specific receipts are in [evidence](evidence/).

```sh
d="$R/dev"
python3 -B "$P/truth.py" "$d" 20261229
python3 -B "$P/capsule.py" "$R" "$d/input" "$d/control" control
python3 -B "$P/isolate.py" "$R" "$d/product1" workloads
python3 -B "$P/isolate.py" "$R" "$d/budget_direct" flow direct 2 budget
for mode in serial paired13 paired; do
  python3 -B "$P/capsule.py" "$R" "$d/input" "$d/$mode" "$mode"
done
python3 -B "$P/score.py" "$d" control serial paired13 paired
python3 -B "$P/isolate.py" "$R" "$d/candidate" products
python3 -B "$P/products.py" score "$d" product1 candidate
python3 -B "$P/isolate.py" "$R" "$d/budget_serial" flow serial 2 budget
python3 -B "$P/interaction_report.py" "$d" budget_serial
python3 -B "$P/isolate.py" "$R" "$d/interaction" interaction
python3 -B "$P/interaction_report.py" "$d" interaction
```

Create `$R/dev` with truth.py on the first run only. A rerun must retain the
inputs and use distinct output names. The two collectors use the Linux
bubblewrap command at /usr/bin/bwrap. Model launch requires a loopback-only
network namespace. Never run the internal launch or driver scripts directly
in a networked shell. The control program is the direct Python reference.
Only the opt-in supervisor arms launch Rust workers. The separate blind,
witness and one-tool-budget probes are different diagnostic workloads.
No probe changes the locked prompt, profile or calibration of a live app.

For the optional comparison, run `stage_server.py "$R" b13368` then

```sh
python3 -B "$P/isolate.py" "$R" "$d/versions" ablate all stock v1.2.0
python3 -B "$P/ablation_report.py" "$d" versions
```

The newer release stays in its own directory and cannot serve a Rust worker.

## Private host interface

`$R/target/release/ft-lab "$R" serial` reads newline-delimited JSON on
stdin. Use [Client](driver.py) from the checkout. One trusted local issuer
serializes command writes and retains original authority and evidence. No
public listener, network endpoint or untrusted input is supported on the
control pipe. One job can contain two independent first legs. Explicit
`paired` runs those with two inference threads each. `serial1` and
`serial2` vary prefill threads for probes. Qwen generation keeps four
threads. Each worker verifies the full GGUF and server install before
listening. The child endpoint must belong to its recorded PID. Secrets are
fresh, local and excluded from receipts.

* Bind a positive session to a lane and immutable scope. Increment the epoch
  at each rebind. Scope includes case, revision, canvas, knowledge edition
  and grant. The host authenticates these values. A role name is insufficient
  evidence of user authorization.
* Submit increasing job IDs, absolute budget expressed as remaining
  milliseconds, and the complete native JSON text. Two first legs receive
  the very same bytes. Only the supervisor changes chat cache permission.
  It returns one terminal result per job and withholds partial replies.
  Review must use the gated CLI wrapper. `Client` alone supplies transport,
  never a tool grant.
* `status` returns active job and worker identities. `cancel`, `revoke`
  and `hold` terminate owned work. Import hold also unloads residents and
  rejects admissions until released. `reserve` adds synthetic pressure
  without allocating RAM. A retry is a new submission with new ID after
  fresh authority checks and remaining-time calculation. No automatic
  replay of a failed model request or tool is permitted.
* Fairness is round-robin across sessions within a priority. Interactive
  chat and lookup outrank review and pair, which outrank indexing. The
  20-second quiet period can starve background work under continuous
  foreground demand. Count expirations. Idle workers retire at 300 seconds.
  The experimental `scoped` argument permits a plain chat continuation
  only after explicit acceptance of the earlier response digest. All
  transcript content and settings must match. A new grant invalidates it.
* Stop by closing the control pipe or issuing `shutdown`. Check teardown
  before retry. Roll back by leaving this opt-in executable unused. No
  production state, calibration, model manifest or flags are changed.

Every raw request, response, failure and detailed process trace stays in
external scratch. Compare semantic CLI answers and exact wire digests
separately. Upstream stream timings measure first content or tool delta
at the local gateway. Tool-bearing and review turns wait for complete validation.
Plain chat can relay exact provisional text frames. These times cannot establish first paint in a desktop UI.

## Scoped native chat and policy fixtures

Use the metered `dialogue` commands below. These are synthetic
OpenAI chat streams on the pinned 32K server. The optional `stream` argument
after `scoped` or `uncached` enables provisional plain-chat text on the
private Rust pipe. The host checks sequence, authority, generation and final
text. No partial output grants tools, creates a receipt or authorizes caching.
The DSH agent stream is measured separately from this host pipe.

`"$R/target/release/laptop-policy" < "$P/laptop.json"` runs the portable
offline simulator. The fictional numbers and 1-second freshness bound are
test inputs. No physical adapter or driver is read. A simulated fit has no
authority to load hardware. Multiple slots increase the assumed charge.
Review still reserves the full 32K physical context on the shared profile.

## Limits, cancellations and mixed sessions

Run all Python entry points at the checkout root with `-B`. Current fault
checks kill exactly one owned server with a verified pidfd, reserve memory
in the scheduler without allocating it, and verify process disappearance.
`contract_refused` for an oversize pair is deliberate. Both actual servers
reject it at their physical batch guard with HTTP 500. No child output
becomes a valid vote on that path. The device-free simulations do not depend
on server processes.

```sh
for lane in pair lookup chat review; do
  python3 -B "$P/isolate.py" "$R" "$d/limits_$lane" limits "$lane"
done
for mode in serial resident; do
  python3 -B "$P/isolate.py" "$R" "$d/sessions_$mode" sessions "$mode"
done
python3 -B "$P/session_report.py" "$d" sessions_serial sessions_resident
```

The only supported tool in this synthetic gateway is a read of original
page R1. A scope's host rechecks the active task, tool budget, history,
knowledge edition, exact page hash, UTF-8 byte range and citation at return.
The model does not receive the oracle. The synthetic records and mini index
do not establish desktop KB compatibility. Each CLI gets an isolated home.
The host provides explicit prior messages in the initial text and rebinds
the next invocation. This is separate from native multi-message streaming.

Rust checks job shape and duplicate keys before foreground preemption.
Each priority rotates the ready sessions in arrival order, with a FIFO per
session. Strict priority and grace can starve indexing under sustained load.
`resident` is opt-in, permits co-resident embedding and Qwen only after
both fit under the live limit, and never admits two active generative turns.
`paired13` uses one D1 thread and three D3 threads. Under all modes the host
must drain the private output continuously and discard provisional text on
failure or change in authority. No model has a financial write path.

## Metered CPU runs

At the repository root, use a new scratch directory per attempt. Keep full
receipts and diagnostics in private scratch and publish safe aggregates only.

```sh
python3 -B "$P/isolate.py" "$R" "$R/box-test" probe
for n in a1 b1 b2 a2; do
  case "$n" in a*) policy=uncached;; b*) policy=scoped;; esac
  python3 -B "$P/isolate.py" "$R" "$R/dev/repeat_$n" dialogue "$policy" 6 8
done
python3 -B "$P/dialog_report.py" "$R/dev" repeat_a1 repeat_b1 repeat_b2 repeat_a2
```

An outer PID namespace exposes only loopback, selected read-only lab modules,
verified executables and model files, the pinned manifest, three cgroup
readouts and an empty write volume. DSH has an inner namespace with no
model files. The monitor refuses a shared PID namespace. It samples every
50 ms, so very brief peaks can be missed and summing RSS can double count
shared pages. The tree excludes the observer and namespace guardian. A
separate maximum for any one child, CPU time, faults and surviving processes
are recorded. Setup including launch and CLI inventory is inside arm wall
time, outside per-turn clocks. The host reads the hash-pinned result and
checks the worker receipts before comparing performance.

To replay the foreign engine probes first follow stage_challengers.py and
ikbuild.py with external scratch. The latter uses the official archive and
the upstream build generator in a private copy of common. No source checkout,
credentials, network, live data or model substitution enters the namespace.
Build IDs use the actual source and binary digests. Ignore the generated
Git version inside an archive build. Issue each engine alone, e.g.

```sh
python3 -B "$P/alternate.py" "$R" ik qwen35-9b "$R/dev/input" "$R/dev/ik_qwen35-9b"
```

The dedicated comparison driver cannot choose a foreign engine for a Rust
request. Preserve the 13 GiB process address-space limit on this VM.

## Rechecking inputs and cleanup

```sh
python3 -B "$P/provenance.py" "$R" --download
"$R/target/release/laptop-policy" --matrix
for name in lifetime circuit faults; do
  python3 -B "$P/isolate.py" "$R" "$R/dev/$name-recheck" "$name"
done
python3 -B "$P/resilience_report.py" "$R/dev" -recheck
```

The metadata download fetches only public publisher records if absent.
Retain the pinned Node distribution as `$R/node.tar.xz`. A later offline
check can omit `--download`. [Verification receipt](evidence/verified.json)
includes role, immutable revision, bytes, digest, GGUF header fields,
publisher README digest, release identity, reviewed Node, npm, CLI and the
local inventory. It excludes templates, token tables and binaries.
See [the original notices](../../THIRD_PARTY_NOTICES.md#L33-L40) and
[Liquid AI terms](https://huggingface.co/LiquidAI/d1-2B-GGUF/blob/4a181094d1b6addfaa3a0956f78e7ab2aa406a0c/LICENSE)
including the revenue threshold in sections 1 and 5 before any commercial
deployment. No license or distribution permission is inferred here.

The fault suites require the isolated namespace. The circuit test omits
a read-only mount and never modifies the verified D3 file. It expects
two failed starts, refusal of the third pair and a successful unrelated
embedding. An open circuit requires a new verified supervisor for retry.
A duplicate submission receives a negative acknowledgement and cannot
replace its live predecessor. The lifetime test kills the owned supervisor
during startup and during an active pair. A private subreaper collects the
adapters and servers. The new host starts from the original complete packet
and compares both native digests to the direct control.

The separate in-memory CLI diagnostic uses an ephemeral 32K profile and
a lab driver in place of the one-shot entry. It leaves the official CLI,
Cordis services, model transport, event store and MCP implementation
unchanged. Two sessions use separate grants and complete native histories.
Allow only one live turn and verify the CLI event sequence at return.
An initial plugin setup callback mistakenly returned its installation
result to the Harness commit hook. The corrected callback returns nothing.
Probe runs deliberately deny dispatch and count as no model results.


## Live sessions, scheduling and withdrawal

```sh
python3 -B "$P/isolate.py" "$R" "$d/source_first" live resident grounded 4
python3 -B "$P/live_report.py" "$d" source_first
python3 -B "$P/isolate.py" "$R" "$d/cli_probe" cli_play text-probe 1
for mode in buffered uncached scoped; do
  python3 -B "$P/isolate.py" "$R" "$d/text_$mode" cli_play "$mode" 1
done
python3 -B "$P/cli_report.py" "$d" text_buffered text_uncached text_scoped
for mode in serial resident; do
  python3 -B "$P/isolate.py" "$R" "$d/mix_$mode" mixed "$mode"
done
python3 -B "$P/mixed_report.py" "$d" mix_serial mix_resident
```

The live source-first script uses two session objects inside one real CLI,
a synthetic in-memory host and a fresh profile. Each first turn needs an
authorized original-page read. Only that session's exact messages, tool
correlation and reply can return on a later turn. No history is trimmed.

The text test has an empty tool catalog from initialization. Its trusted
plugin observes `agent/assistant-stream` events for the actual current agent,
using the Linux monotonic clock in the same VM. It checks the assembled CLI
text, session event sequence and final status independently of upstream SSE.
The handler forwards intact frames including the original stream identifier.
The Rust supervisor verifies the final raw prefix, resulting text and authority.
A provisional fragment cannot complete a turn. The proxy holds the terminal
event and usage until the whole upstream stream has been checked. No receipt
or cache acknowledgment is issued for abandoned output. This narrow path
does not forward early tool calls, hidden reasoning, schemas or review text.

An isolated attempt keeps `meter` and `receipts` in its new scratch directory.
A successful `pin` identifies code, binary, counts and the raw result digest.
A failure can have a separate `failed` record. An incomplete directory,
a failure record or inconsistent memory and process evidence cannot score.
Historical pilots used earlier runner versions. Compare like-for-like arms
only, preserving initial errors and denied attempts.

## Committed first-judge campaign

Use the public development panel first. It replays three already generated
cases plus their exact option reversals through the same collection and
reveal path. The two rounds pass through control, serial, paired13 and paired
in forward then reverse order. Retain every failed directory.

```sh
python3 -B "$P/holdout.py" pilot "$R" "$R/panel-dev" > "$R/panel-dev.spec"
python3 -B "$P/holdout.py" run "$R" "$R/panel-dev" "$R/panel-dev.spec"
python3 -B "$P/holdout.py" reveal "$R" "$R/panel-dev" "$R/panel-dev.spec" > "$R/panel-dev.json"
python3 -B "$P/paired_summary.py" holdout "$R/panel-dev.json"
```

Once validation is complete, generate a new independent 192-bit seed in
private scratch. The freeze command uses 36 synthetic originals across
column, mirror and trace tasks. Independent SQL joins compare full original
IDs, source positions, times relative to the synthetic reference,
counterparties, currencies, scaled amounts and all rivals as applicable.
The checker compares per-currency integer totals with Decimal totals.
The second option order never adds a second original to those totals.

```sh
python3 -B "$P/holdout.py" freeze "$R" "$R/fresh" > "$R/commitment.json"
```

Publish only the emitted commitment as evidence/frozen.json and verify its
branch SHA before collection. Use that file as the additional argument to
both run and reveal. Until all 80 arm receipts are pinned, inspect only
progress counters, capsule digests and resource status. The capsule exposes
one packet slice and an empty result volume. No generator, seed, answers,
other results or production dataset is mounted. A complete, unchanged arm
can be resumed at the next boundary. A partial arm is retained and stops
that campaign, with no replacement or result filtering.

```sh
python3 -B "$P/holdout.py" run "$R" "$R/fresh" "$P/evidence/frozen.json"
python3 -B "$P/holdout.py" reveal "$R" "$R/fresh" "$P/evidence/frozen.json" > "$R/revealed.json"
python3 -B "$P/paired_summary.py" holdout "$R/revealed.json"
```

For a public replay of a completed panel, pass the revealed JSON to
`holdout.py replay "$R" "$R/replay" "$R/revealed.json"` and use the resulting
local spec with run and reveal. The inputs must match the earlier
commitment. New binary and runner hashes are recorded as new experiments.

### Estimands fixed before scoring

One process-cold request per arm uses an absent process and unknown OS file
cache. A matched block contains six or eight packets with both choice
orders intact. The ten blocks are visited twice in reverse order with the
strategy order also reversed. Per strategy there are 20 starts of each
judge, 20 cold and 124 warm pair timings, 144 offers and 36 distinct
originals. Choice reversals and repeated visits are dependent. Sample P50
and P95 use nearest ranks. The descriptive intervals resample the ten
matched blocks 4,000 times with replacement, keeping both visits together,
and use the 2.5th and 97.5th percentiles of candidate minus direct control.
These describe this run's variation. They do not establish equivalence.

The primary measures are both answers correct per minute including the
allocated share of generator and audit time plus independent readback,
CPU seconds per jointly correct packet, and P95 host pair time. Also
report the isolated capsule wall rate, acceptance gates, abstentions,
wrong proposals, worker identities, native durations, actual overlaps,
resource and memory events. Record all raw-byte, probability, confidence,
token and routing differences from the first matched control, including
the second control. A per-currency original is never folded or posted.
Settlement throughput is zero and its unit cost undefined. A nonzero
quality regression or route drift precludes promotion.

### Independent publication checks for the M22 campaign

Use the [publication reader](ft25/panel_public.py) outside all
inference processes. It changes no packet, trial, scorer or gate. For
the public development pilot set `spec="$R/panel-dev.spec"`. For
the fresh comparison, validate the locally generated commitment first,
review its complete contents, publish it alone with the recovery notes,
and verify the remote commit before running. Recheck the exact
`spec="$P/evidence/frozen.json"` before collection.

```sh
python3 -B "$P/ft25/test_panel_public.py"
python3 -B "$P/ft25/panel_public.py" check "$R" "$spec"
```

The check requires the locked M22 source, binary, schedule and digest
structure. It reads no seed, evidence packet or label. The pilot has
eight arms and 48 pair offers. The fresh run has 80 arms and 576 pair
offers. Preserve all incomplete directories, failures and stamps.
Only the original reveal command above can provide the post-run input.
Use these commands after the corresponding reveal, writing to fresh
private files for review.

```sh
python3 -B "$P/ft25/panel_public.py" publish "$R" "$R/panel-dev" \
  "$R/panel-dev.spec" "$R/panel-dev.json" > "$R/panel-dev.public"
python3 -B "$P/ft25/panel_public.py" publish "$R" "$R/fresh" \
  "$P/evidence/frozen.json" "$R/revealed.json" > "$R/fresh.public"
```

Publication rechecks the entire closed chain before reading the reveal.
It checks measured role identities, both choice orders, overlap, failure
accounting, original counts and strings of scaled units per currency.
All original amounts in this synthetic generator have scale two, including
the synthetic JPY rows. No currency convention, conversion or rounding
is inferred. Each original contributes once to those totals. Both visits
and both directions remain in the offered-packet denominator. The
original scorer and matched cohort estimator supply the results. The
projection replaces individual drift positions with counts and includes
separate maxima for probability and confidence drift, the two existing
threshold comparisons, response-order digests and preparation costs.

Only commitments, summaries and public provenance are eligible to leave
the isolated store. Do not publish the revealed JSON, seed, raw receipt
files, labels or answer positions. The six synthetic publication tests
have no bearing on model performance or formal adoption.

## M22 reverse mixed order

Use [multi_queue.py](ft25/multi_queue.py) for the private mixed series
from the Linux setup above. This is separate from the registered FT25
review and its foreground lease. The original [M21 pair](evidence/mixed20.json)
has SHA-256 `f299ae50a145b07cfe014844da09f2ba819a5ccb426726522d500fee8a6923f9`.
The ten mounted source digests and M22 supervised executable match.
Keep both historical arms. The reader reopens the original pinned
measurements and checks both complete records against the public object.
Run only the two remaining workloads, in the given order, with empty
destinations. Keep every failed directory. Never drop a failed job.

```sh
python3 -B "$P/ft25/test_multi_queue.py"
python3 -B "$P/ft25/multi_queue.py" prior "$R/dev"
python3 -B "$P/isolate.py" "$R" "$R/dev/mix21_resident" mixed resident
python3 -B "$P/isolate.py" "$R" "$R/dev/mix21_serial" mixed serial
python3 -B "$P/ft25/multi_queue.py" all "$R/dev"
```

The earlier two retained runs reproduced exactly under the original
reader. The new prior-only projection, including the final newline,
has SHA-256 `0b90418a0c8170f5d63519ff15aea3786e9cb12e235568adcf1be6d37d234511`.
All four original raw chat replies differ across the two arms.
Answer digests, rendered input digests, token counts, vectors, ranks,
first-judge bytes and the one incorrect pair agree. Five checks cover
altered work, timings, worker identities, queue fairness, process
cleanup and the public projection.

The four-arm comparison needs complete job and process receipts.
Any missing response or worker, changed order, overlapping native
calls or failed isolation invalidates that comparison. An incorrect
answer remains charged. The primary rate is correct jobs divided by
whole arm wall time, across both orders. Queue latency includes waits
behind higher priorities. Separate the two equally backlogged index
sessions from unrelated arrivals. Pooled tails mix four kinds of work.
Per-class samples below 20 report nearest-rank P50 and maximum only.
The two orders are dependent repeats of one scripted burst. The
measured reference has no authority to change eligibility or post funds.

## M22 interruption and boundary series

The old [lifetime, circuit and fault checks](evidence/resilience.json)
and [size refusals](evidence/limits.json) remain separate. Use the M22
[offline reader](ft25/recovery_public.py) after all seven positions
exit. These are disposable Linux child processes and simulated
pressure reservations. No host-wide fault, real memory exhaustion
or speed credit. The new reader reopens the original observer,
checks each loaded source and executable digest, and retains direct
HTTP error response hashes without copying error bodies or process
numbers. Where the historical host omitted a per-request worker
receipt, successful exit and the known code establish only that its
inline checks passed. Do not reconstruct the missing observation.

```sh
set -eC
d="$R/dev"
python3 -B "$P/ft25/test_recovery_public.py"
for name in lifetime circuit faults
do
  python3 -B "$P/isolate.py" "$R" "$d/${name}_m22" "$name"
done
for lane in pair lookup chat review
do
  python3 -B "$P/isolate.py" "$R" "$d/limits_${lane}_m22" limits "$lane"
done
python3 -B "$P/ft25/recovery_public.py" "$d" > "$R/recovery.public"
```

Eight [reader controls](ft25/test_recovery_public.py) cover the older
process and role evidence, missing cleanup, restart and worker mismatch,
premature reuse, exposure of partial results, vector drift and missing
rivals. Count all 27 scheduled fault outcomes even when a failure was
expected. An invalid position stops the complete comparison. Retain
it separately and collect only previously unstarted positions.

## M22 native dialogue readback

Use the complete [streaming transcript commands](RUN.md) with new
directories for this series. No changes to the earlier reader or
prefix policy. Check the four retained runs first. Their
[historical receipt](evidence/repeats.json) SHA-256 is
`108682e452fb8d85387e69a6e0ce2df21c057e0121e19423178edeea5472bbbc`.

```sh
set -eC
python3 -B "$P/ft25/test_dialogue_public.py"
for n in a1 b1 b2 a2
do
  case "$n" in
    a*) policy=uncached ;;
    b*) policy=scoped ;;
  esac
  python3 -B "$P/isolate.py" "$R" "$R/dev/dialogue_m22_$n" dialogue "$policy" 6 8
done
python3 -B "$P/ft25/dialogue_public.py" "$R/dev" > "$R/dialogue.public"
```

The [observer](ft25/dialogue_public.py) checks the complete host body,
effective request and rendered prompt separately. The scoped switch
changes the cache permission on eligible calls. All answers and
responses keep their own digests. Twelve generated turns and one
stale submission are due per arm. The host checks refusal inline.
The stale attempt has no generated tokens or credited latency.
Compare cold, unchanged-scope and transition turns separately.
A first-content observation means provisional text at the host.
The cost includes every rejected submission in whole-arm time.
Four [historical and negative controls](ft25/test_dialogue_public.py)
pass, including byte identities, token accounting, scope withdrawal
and missing acknowledgments. Sample P95 requires at least 20 turns.

## M22 session and interruption verification

Run after the native dialogue series. Preserve every existing arm.
The [session observer](ft25/session_public.py) uses the original
[one-shot session](session_report.py) and [in-memory](live_report.py)
readers. Application Skill validation, the local MCP route and the
actual complete evidence checks run inside the existing isolated
collectors. The [interruption observer](ft25/interruption_public.py)
uses the [original recovery checks](interaction_report.py). Run
from the repository root. A changed report needs a new version.

```sh
set -eC
d="$R/dev"
python3 -B "$P/ft25/test_session_public.py"
python3 -B "$P/ft25/test_interruption_public.py"
for mode in serial resident
do
  python3 -B "$P/isolate.py" "$R" "$d/sessions_${mode}_m22" sessions "$mode"
done
python3 -B "$P/isolate.py" "$R" "$d/interaction_m22" interaction
python3 -B "$P/isolate.py" "$R" "$d/live_memory_m22" live serial memory 0
python3 -B "$P/isolate.py" "$R" "$d/live_grounded_m22" live resident grounded 4
python3 -B "$P/ft25/session_public.py" "$d" > "$R/sessions.public"
python3 -B "$P/ft25/interruption_public.py" "$d" > "$R/interruption.public"
```

The initial historical read stopped at the manifest when launched from
the wrong directory. From the repository root it rejected the assumption
that both Harness clients used an identical lookup. The shipment query
in [sessions.py](sessions.py) includes a location qualifier absent in
[live.py](live.py). The versioned observer now checks each client
against its own **exact** input. No normalization or alternate prompt
acceptance. The two requests for case one are 658 and 642 bytes.
Do not compare their latency as an optimization. The retained CLI also
has real session continuity and a different plan. Historical readback
matched both live histories, all six one-shot offers and all four worker
inventories. Six [binding controls](ft25/test_session_public.py) passed.

Three [interruption controls](ft25/test_interruption_public.py) separate
the valid page delivery, a tool executed under an active grant but
withdrawn before delivery, and one explicit tool-free retry of the
original preempted review. Its first attempt, foreground activity,
withdrawal, startup and retry share one 360-second limit. This M22
exercise never supplies an extra retry or a substitute budget for a
registered 1,800-second FT25 investigation. A prior blind retry was
incorrect. Keep all mismatches. No prompt, local process ID, raw
application reply or tool body is needed in the projected receipts.

## M22 original disagreement · controlled 2+1 readback

This is the existing [development diagnostic](flow.py). Its one
synthetic reference question is separate from both Cloud 2 failure
histories. It cannot score business decisions. The original
[chain](evidence/chain18.json) identifies a 752-byte request with
SHA-256 `2e15421af2a735a9007efcd3912f57b34af51ce9d8c9a96999a0bb802aa9d966`.
The [new observer](ft25/development_chain.py) reproduced the earlier
direct and serial histories, including both judges and all reads.
The prior command emits
`8ae9da341e067832558bcb465a448a239b8408ab2b20ecb44bf8effa8971ee12`.
Four [source and stage controls](ft25/test_development_chain.py) pass.

Use the unchanged M22 experiment after the session series. The
current direct control establishes the baseline. Repeat twice with
reversed strategy order. Four threads per sequential judge versus
two per concurrent judge, the same four-thread Qwen stage, a fresh
Harness per stage and one original-source tool delivery. Preserve
the 180 s pair, 360 s review, 240 s call, 180 s final call and
1,800 s overall limits of this exercise. No other tool, retry or
premature response. Only the dedicated investigation gets the prior
suggestions. The blind stage must remain tool-free. Do not supply
the readback or old results to the workers.

```sh
set -eC
d="$R/dev"
TMPDIR="$R" python3 -B "$P/ft25/test_development_chain.py"
python3 -B "$P/ft25/development_chain.py" prior "$d"
for pos in direct_a serial_a paired_a paired_b serial_b direct_b
do
  python3 -B "$P/isolate.py" "$R" "$d/flow_m22_$pos" flow "${pos%_*}" 2 budget
done
python3 -B "$P/ft25/development_chain.py" publish "$d" > "$R/chain.public"
```

Compare each ordered input, confidence, full probability digest,
choice, timing and response to direct. Keep tool ID normalization
separate from original wire and rendered prompt equality. Check the
frozen reference, counts and scaled totals per currency, retaining
all three rivals and their source, reference and observation digests.
The source has no unique exact match. A consistent reply is a
diagnostic outcome and remains unresolved. A disagreement with the
source stays in the denominator. Keep every failed arm separately
and never repeat a partial capture. Report individual times only.

## M91 · Versioned M22 post-run readback

Keep the original freeze, pilot, run, pins, budgets and scorer.
The original reveal command above fails on the very first stamp at
[holdout.py line 170](holdout.py#L170). A later assignment to
`verified` makes it a local proposal counter throughout the function.
The pilot's first attempt raised UnboundLocalError with zero output
bytes before accessing the seed. Keep that attempt. No inference retry.

After all eight or all 80 pins, use [reader v2](ft25/panel_reveal_v2.py)
for the reveal step only. It requires the original file at SHA-256
`d3feff6db31c6d9b70abc5f2ca0af2bc6a0097290744b9d44d9109230c7bab56`.
Its function must be byte-identical except for qualifying the one
verifier call as `holdout.verified`. All imported functions must be
the originals. The reader first checks the exact published schedule
and the complete chain independently. Use fresh private output files.

```sh
set -eC
python3 -B "$P/ft25/test_panel_reveal_v2.py"
python3 -B "$P/ft25/test_panel_public.py"
python3 -B "$P/ft25/test_panel_tree.py"
# For the development pilot
d="$R/panel-dev"
spec="$R/panel-dev.spec"
report="$R/panel-dev.v2.json"
# For the separate committed fresh panel use these assignments instead
# d="$R/fresh"
# spec="$P/evidence/frozen.json"
# report="$R/revealed.v2.json"
python3 -B "$P/ft25/panel_reveal_v2.py" "$R" "$d" "$spec" > "$report"
python3 -B "$P/paired_summary.py" holdout "$report" > "$d.estimate"
python3 -B "$P/ft25/panel_public.py" publish "$R" "$d" "$spec" "$report" > "$d.public"
```

Keep the report and estimate private. The [pilot projection](evidence/ft25_panel_pilot.json)
is sufficient for the separate [worker cost reader](ft25/panel_tree.py).
Verify the committed pilot with

```sh
python3 -B "$P/ft25/panel_tree.py" "$P/evidence/ft25_panel_pilot.json" \
  5401b270cfba27a6d006e19041c76408b804f6f8342f7f0faeb0dbcbb145cf58
```

The pilot cost output with newline hashes to
`b75edec04a5822a423c5f6c329f807d54282faf954a786c1095104c473af04ce`.
The scorer's top-level CPU totals, unit costs and CPU intervals use
the outer launcher counter. They are preserved but cannot represent
worker cost on this host. The receipt meter inside the namespace
waits for the worker tree and records a separate child CPU total.
The supplement adds those readings over the registered order,
including both visits. The denominator of correct pairs stays
unchanged. For ten blocks use the original paired bootstrap scheme
on these child CPU differences. No interval for the one-block pilot.
The counter still excludes guardian sampling and external readback.

## Offline public CPU readback

[The snapshot reader](ft25/cpu_replay.py) uses Git and Python. Run
from the root of this dedicated branch with its history available
locally. The test was exercised with Linux Python 3.12.14 and 3.11.18.
No package installation, model, compiler, remote service or live
application is needed for this readback.

```sh
set -eo pipefail
P=research/cloud_ai_runtime
python3 -BEs "$P/ft25/test_cpu_replay.py"
python3 -BEs "$P/ft25/cpu_replay.py" | sha256sum
```

Expected stdout SHA-256 including the final newline is
`95790aad8865b0fcf70080a8b07c760037675d214e82984abbd893418f38dbaa`.
Omit the last pipe to read the JSON. It lists eight clean build
identities, readback digests and per-study observations. Its 22
verifier results are distinct from the archive inventory. The
reader checks 447 frozen source, lock and data files including 90
JSON receipts against `9bd1def8bef8ec55fcbe11ec1bb3828e84585b45`
before and after verification. The SHA-256 of the sorted file digest
map is `0800669a23e3b2a3fa3293228ae02266e55ceef35f2e0e04ecd002e53aa5cd98`.
The V12 confirmation set is absent by the registered rule.
The two application interface sources used by the offline V5 reader
are separately pinned and read without starting the app.

For the two additional checks, first stage the pinned public material
as in [the attempt readback](ft25/INTEROP.md#public-attempt-readback).
Do not mix editions. This invocation reads the public files without
executing counterpart code or contacting GitHub.

```sh
python3 -BEs "$P/ft25/cpu_replay.py" --peer "$V" "$TRANSPORT" | sha256sum
```

The 24-reader result hashes to
`67dc91485735729791e88f5548d0d57fcf41726226d70afc11a6ee03ac1a9c60`
on both tested interpreters. A substituted transport failed with
empty stdout. Without the extra files the original producer
observations remain present and the peer comparison is explicitly
unperformed. Neither form reconstructs raw traces, remeasures wall
time, validates a current physical worker or grants any authority.

The output keeps four runtime verification values unknown, four
business verification values false, four recorded adoption counts of
zero and four unknown measured writes. The separate bounded prefix
retains its limit of 131,072 bytes, 131,073 observed bytes and missing
terminator. It cannot qualify as an attempted improvement.

## Exact CPU timing audit

From the same checkout, use Git and either tested interpreter to
read the three published V9 and V12 studies without a model or network.

```sh
set -eo pipefail
P=research/cloud_ai_runtime
python3 -BEs "$P/ft25/test_cpu_charge.py"
python3 -BEs "$P/ft25/cpu_charge.py" | sha256sum
```

Expected stdout SHA-256 including the newline is
`9aa9259903db45463a53087515f5d2812e5b76414944f788783737c80d914976`.
The [supplement](ft25/cpu_charge.py) verifies the frozen commitments
and 42 ordered visits. It sums collection, readback and the declared
preparation charge for each visit in integer nanoseconds. It checks
all 21 pooled totals and rates and all 42 single-visit rates, rounding
each final ratio once to nearest with ties to even. A change of 0.001 ms
or 0.000001 correct pairs per minute to a tested total or rate fails.
There was no discrepancy in the public measurements. No change of
scoring rule, profile selection, amount or acceptance follows.

An earlier full Python suite printed both suites OK but the launch
wrapper returned failure. With an explicit status check a separate
run failed [the frozen synthetic comparison](ft25/test_lane_readback.py#L130)
with 17430.367 versus 17430.366 ms. Subsequent suite success does
not remove that failure. The original test uses a measured synthetic
readback time. The [new controls](ft25/test_cpu_charge.py) reproduce
the difference using 30,366,500 ns plus 17,400,000,000 ns on both
interpreters. The legacy floating total rounds up. Rounding the
displayed component first gives the lower value. The exact total
is tied, so the independent integer check gives 17,430,366 microseconds.
At one nanosecond either side the two legacy calculations agree.
The actual failed run did not retain nanosecond inputs. The synthetic
boundary demonstrates a mechanism, without inferring those lost digits.
Keep the historical assertion and results intact.

## Public foreground and mixed-queue check

The [additional reader](ft25/cpu_foreground.py) requires the same
local history as the CPU snapshot check. Run at the repository root.
It verifies the desktop manifest by its historical digest without
opening an application, model, runtime installation or private trace.
The source commits, measured executable digest and three exact
archives are pinned in the reader.

```sh
set -eo pipefail
P=research/cloud_ai_runtime
python3 -BEs "$P/ft25/test_cpu_foreground.py"
python3 -BEs "$P/ft25/cpu_foreground.py" | sha256sum
```

Expected stdout SHA-256 with newline is
`86f9e7bc7354f670c04b3358a3f0846005ae8bcdd5b48873446f9ebfc9e1c1d3`
on Python 3.11.18 and 3.12.14. The projection omits process and
session identifiers, original text, local directories and raw frames.

* [CLI series](RESULTS.md#m22-cli-series--two-orders-full-history)
  covers 78 turns. Reconstruct each original CLI body, submitted
  request, effective request and before/after history from the public
  generator and verified answers. All 234 request digests match.
  The first reconstruction used the host's envelope order and plain
  user text. It matched the histories but none of the three request
  forms. The staged provider file `openai-completions.js` had SHA-256
  `528d9347477e0362545abf35a84a59bb8f5e74d3627011564f77b67f28c12a1c`.
  It serializes user text as parts here. The host removes messages,
  normalizes them and appends them again before dispatch. The reader
  follows those boundaries. All 20 scoped continuations recorded hits.
  All transitions and the other two modes recorded none.
* The CLI clock precedes the host's post-flush stamp by 68,954 ns
  on one of 52 streamed turns. The sender stamps after flushing
  the pipe. Keep the two clocks and the original ordering checks.
  Subtracting them does not measure one-way delivery latency.
* [Mixed series](RESULTS.md#m22-mixed-series--both-orders) checks
  the original two complete records against the four-arm projection.
  The reverse visits preserve the same assignments, queue order,
  reported index share, verified outputs and one wrong pair each.
  Each comparison to first serial has four changed raw chat replies.
  Both modes retain 22 correct of 24 offered. The projection cannot
  establish process identity or native overlap again from the shorter
  reverse records alone. Use the original closure and its checks.
* Python 3.11 initially refused the CLI summary. Five unrounded
  native duration sums differed from Python 3.12 by less than one
  nanosecond each. The new reader sums the original integer microseconds
  and checks exact decimal representation. It keeps the frozen summary,
  calculator and all counts. For example, buffered prefill totals
  629,774,551 microseconds. No timing tolerance was added.

The projection recomputes cost per correct synthetic result and
nearest ranks. It shows maxima and a null P95 below 20 observations
while retaining the historical reader's own summary check. No
inference, new clock measurement or financial decision occurs.

## Current collection boundaries

The early shell blocks above describe historical protocols. The
[incomplete first-judge series](RESULTS.md#m93--fresh-campaign-stopped-without-reveal)
is closed to further execution or scoring. Never apply the historical
fresh-panel reveal, resume or replacement commands to its material.
Use only the published reader and fixture version that belongs to
each completed observation. Run new experiments in unused external
locations. Keep the old release, labels, receipts and diagnostics
immutable. The [V9 protocol](ft25/LANES.md) uses distinct authorities,
source draws and commitments.

For a quick readback on an ordinary CPU checkout, use the public
checks linked from [the handoff](CPU_HANDOFF.md). The isolated native
drivers need the exact staged products, toolchain and Linux facilities
described above. A synthetic pass or hash check cannot substitute for
a physical run or supply a business outcome.
