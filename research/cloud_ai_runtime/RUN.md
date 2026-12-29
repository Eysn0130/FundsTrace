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
d="$R/replay"
python3 -B "$P/truth.py" "$d" 20261229
python3 -B "$P/control.py" "$R" "$d/input" "$d/control"
python3 -B "$P/workloads.py" "$R" "$d/input" "$d/product1"
python3 -B "$P/driver.py" "$R" "$d/input" "$d/serial" serial
python3 -B "$P/driver.py" "$R" "$d/input" "$d/paired" paired
python3 -B "$P/score.py" "$d" control serial paired
python3 -B "$P/products.py" "$R" "$d/input" "$d/candidate"
python3 -B "$P/products.py" score "$d" product1 candidate
python3 -B "$P/faults.py" "$R" "$d/input" "$d/faults"
python3 -B "$P/flow.py" "$R" "$d/input" "$d/flow_direct" direct
python3 -B "$P/flow.py" "$R" "$d/input" "$d/flow_serial" serial
```

For the optional comparison only, run `stage_server.py "$R" b13368` and
then `ablate.py "$R" "$d/input" "$d/versions" all stock v1.2.0`. Use
`ablation_report.py "$d" versions` for scoring. This path keeps the
newer release in its own directory and cannot make it a Rust worker.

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
at the local gateway. The CLI bridge validates a complete reply before
relaying it. These times cannot establish first paint in a desktop UI.

## Scoped native chat and policy fixtures

Use `dialogue.py "$R" "$d/dialog_uncached" uncached 14` followed by
`dialogue.py "$R" "$d/dialog_scoped" scoped 14`. Compare both using
`dialog_report.py "$d" dialog_uncached dialog_scoped`. These are synthetic
OpenAI chat streams on the pinned 32K server. The optional `stream` argument
after `scoped` or `uncached` enables provisional plain-chat text on the
private Rust pipe. The host checks sequence, authority, generation and final
text. No partial output grants tools, creates a receipt or authorizes caching.
The DSH path still validates complete native replies before forwarding.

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
  python3 -B "$P/limits.py" "$R" "$d/limits_$lane" "$lane"
done
for mode in serial resident; do
  python3 -B "$P/sessions.py" "$R" "$d/sessions_$mode" "$mode"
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
for mode in serial resident; do
  python3 -B "$P/isolate.py" "$R" "$R/dev/sessions_$mode" sessions "$mode"
done
python3 -B "$P/session_report.py" "$R/dev" sessions_serial sessions_resident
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
