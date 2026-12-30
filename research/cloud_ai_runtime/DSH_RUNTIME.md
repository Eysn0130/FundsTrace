# FT25-DSH-1800 · runtime handoff v1

The [runtime crosswalk](ft25/INTEROP.md) covers requests, evidence delivery,
responses, revocation and build identity.

**In progress.** Use the v2 procedure mount below for both cases. The
original Linux projection missed the issuer Skill. Preserve those trials
as boundary failures. This is a runtime diagnostic for two public synthetic
development failures. No candidate is ready for independent acceptance yet.
The two clocks below are reconstructed from archived send events. They do
not establish that the final generation stalled inside a model.

## Identity and ownership

- Cloud 5 M22 is `45d5ddae4a68d3425ce01b1b5a3a8c856db098af`. The existing
  collection, candidate, thresholds and comparisons remain separate.
- Cloud 2 [source transport](https://github.com/Eysn0130/FundsTrace/blob/684989fb989ea63aede81f09e6a9888ba464d489/research/cloud_2p1/phase2/transport.json)
  is 18,402 bytes. The copy at `7e70bb56d8c77d9329e5509cff3c0906157506dd`
  is byte-identical. SHA-256 is
  `7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6`.
- The first [replay instructions](https://github.com/Eysn0130/FundsTrace/blob/55d55873f4e191f8b7961d295d14edfd1e6dad35/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
  appeared at `55d55873f4e191f8b7961d295d14edfd1e6dad35`. Only the
  read-only diagnostic path and two development sources are in scope.
  Cloud 2 owns evidence, policy, verification, and the independent decision.
  Cloud 5 owns runtime instrumentation and performance measurements.

## Archived observation

| Case | Bytes | Complete original first request SHA-256 |
|---|---:|---|
| window | 1,297 | `ca24d790f473b9e95fc165d7312c664386d44502763e97de2d8732ad64795911` |
| issuer | 1,968 | `3c4ba5dbf19a379365449ea0c69ceb6e746f87ca401983b5fabfdcd10a412fad` |

| Case | First gate | Chats | Confirmed tool deliveries | Final chat sent at, s | Budget then, s | Wall, s |
|---|---|---:|---:|---:|---:|---:|
| window | disagreement | 6 | 4 | 1,410.492 | 389.508 | 1,801.70 |
| issuer | low confidence | 4 | 2 | 1,497.061 | 302.939 | 1,802.88 |

Both ended at `native_http_timeout`. Neither produced a matching terminal
review. First-stage request bytes, role response hashes, probability shapes,
zero generated tokens and all subsequent send and delivery digests are
checked in [the diagnostic receipt](evidence/ft25_baseline.json). The receipt
contains no prompts or answer keys. It preserves the original exposure
boundary between the blind pass and investigation. A successful standalone
blind pass cannot be counted as a completed investigation.

For issuer the largest pre-final chat-to-next-send interval is 746.3 s.
For window it is 431.9 s. Each includes unknown combinations of input
processing, generation, tool execution and host overhead. The original
trace lacks per-token timestamps, final partial bytes, effective cache hits
and live worker identity. Elapsed time beyond 1,800 s includes unwind.
Never add it to the budget. Keep the fixed 180 s first and 360 s blind
limits, final reserve and original question, disclosure order and tools.

## Recheck the public baseline

Use the original dedicated checkout and private scratch `R` described in
[RUN.md](RUN.md). The preparation command creates two new input files
containing just the exact UTF-8 request strings. Do not give the archive
or any expected answer to an inference worker.

```sh
P=research/cloud_ai_runtime
D="$R/ft25/v1"
mkdir -p "$D"
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/Eysn0130/FundsTrace/contents/research/cloud_2p1/phase2/transport.json?ref=684989fb989ea63aede81f09e6a9888ba464d489' > "$D/transport.json"
python3 -B "$P/ft25/transport_v1.py" prepare "$D" | cmp - "$P/evidence/ft25_baseline.json"
python3 -B "$P/ft25/transport_v1.py" audit "$D" | cmp - "$P/evidence/ft25_baseline.json"
```

Only a replay through the registered Harness, unmodified CLI, source-backed
MCP and original blind and investigative passes can count as a full runtime
observation. Binary-only probes, first-only runs and unmatched traces are
separate. A terminal answer still needs independent verification.

## Registered replay v1 · historical mount failure

Cloud 2 [independently crosschecked the archive](https://github.com/Eysn0130/FundsTrace/blob/95a559f5b455a5c69af8e0f8d96db0fb309b52e6/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
at `95a559f5b455a5c69af8e0f8d96db0fb309b52e6`. All 24 sends and six
tool-result bindings agree. No complete review or adoption.

The new [dependency receipt](evidence/ft25_sources.json) fixes the public
diagnostic source set from `684989fb989ea63aede81f09e6a9888ba464d489`.
The same app, desktop and test trees and locked Python dependencies are
available in the base checkout. Only six source helpers from tests are
mounted. The app runs in-process inside a new PID and loopback namespace
with an empty static directory, a fresh synthetic store and no shared
renderer, home, external sockets or archive. The CLI has the original
permission, profile, loopback and budget guards. Authorities remain empty.
Use the hashes and lengths only as admission checks. Material comes from
the original developer generator and registered CSVs. Each new result
directory is single use.

From the repository root, after the setup above and the Linux inputs in
[RUN.md](RUN.md), use CPython 3.11.18, uv 0.13.9 and private caches.

```sh
export UV_CACHE_DIR="$R/ft25/uv" UV_PYTHON_INSTALL_DIR="$R/python"
uv --no-config venv "$R/ft25/venv" --python "$R/python/cpython-3.11.18-linux-x86_64-gnu/bin/python3"
uv --no-config pip sync --no-build --require-hashes --python "$R/ft25/venv/bin/python" requirements-dev.lock
uv --no-config pip check --python "$R/ft25/venv/bin/python"
python3 -B "$P/ft25/replay_deps.py" "$D" | cmp - "$P/evidence/ft25_sources.json"
"$R/ft25/venv/bin/python" -B -m unittest discover -s "$P/ft25"
python3 -B "$P/ft25/box_v1.py" "$R" check_csv sources window issuer
python3 -B "$P/ft25/box_v1.py" "$R" check_transport budget window issuer
# The original v1 native runs lacked the issuer procedure. See v2 below.
```

The first source-only attempt needed an empty static mount for app startup.
The second reconstructed both byte strings, both presentation digests, all
three CSV digests and both manifest hashes. The 39.27 s run required no
model. No process survived. Window covers four original rows and three
targets. Issuer covers three rows and both rivals. This validates the input
boundary only. The actual replay uses Cloud 2's registered observation and
same blind and investigation path. It rechecks these bindings before each
arm and on readback. Keep the database and local raw results private.

The v1 timing observer runs in this disposable interpreter only and delegates
to the original locks, TCP and HTTP readers. It records process launch and
readiness, lease wait, worker PID, process birth and socket ownership,
requests, remaining time, tokenization, first and last observed stream
events, tool receipts, close and shutdown. The independent WireLog is the
authority for actual sends. A client-side send timestamp slightly precedes
the corresponding WireLog event. Count token usage and KV hits only from
explicit server fields. Chunk and delta counts describe transport progress
including interruptions. They cannot substitute for token counts. No
debug logging switch, sampling change, added request field, host timeout
override or evidence shortening is part of this baseline.


## First real Linux observations · M24 observer

[Full synthetic receipts](evidence/ft25_v1_ab.json) bind
`781abcdfc90e3e31bb61e00fec85da95fe5459b1` to both named requests in
window then issuer order. No customer information, prompts, transcripts or
reference answers. Both pairs and both single d1 replies were byte-identical
to the public transport's native JSON. The paired first responses took
4.22 / 11.50 s for window and 6.49 / 17.29 s for issuer, with zero generated
tokens. All times below describe this run. No throughput comparison to
the other machine is warranted.

| Case | Two-first elapsed s | Chats | Deliveries | Product outcome |
|---|---:|---:|---:|---|
| window | 648.11 | 10 | 8 | Investigation matched, review vote unmeasured |
| issuer | 75.90 | 1 | 0 | Blind match only, investigation blocked by missing procedure |

Window matched the first seven sends and both host payload digests. The
first result had the same schema, arguments and result digests, with a
different live call ID. The next two calls had the original arguments and
different result hashes. The fourth had different arguments. The archive
lacks enough raw data to identify every cause. The actual fourth delivery
had 1,517.74 s remaining, so the unchanged policy offered more tools.
After eight calls it withdrew them with 1,387.98 s left and disabled
prefix reuse. The final chat's headers took 38 ms and first keepalive took
30.06 s. The first text arrived at 227.69 s. b12548 reported 4,829 uncached
prompt tokens in 227.68 s, then 17 generated tokens in 6.31 s. The full
10 chats reported 28,725 cached and 10,635 newly processed prompt tokens.
The final reply's dominant cost on this machine was prefill. Keepalives
show why a connected stream can look idle. This does not establish the
missing internal timings of the archived failure.

Issuer matched its first four sends. `procedures.block` then correctly
refused the missing registered Skill before a second CLI launch. The
transport's last `terminal_match` is true for the blind exchange only.
`review_stage_procedure_mismatch=1` and `review_terminal_matched=0`
control the full investigation result. The independent summary checks
this distinction. A reversed run repeated that failure at 83.85 s.
Preserve both attempts in the denominator. No outcome qualified for a
business write. Read-only counterpart handoff unchanged at
`98aa56af1a98b60117f6c8387fefb37d6981e409`.

## Registered replay v2 · unchanged product with verified Skill

The resource tree in both checkouts is
`7f5b62511e120cd2758d05a8b5949fd1b8b4224e`. The only additional resource
is `resources/review-skills/pair-correspondence/SKILL.md`, SHA-256
`87ea1412c726174e78e920fc3123eed14c552470e115b1727b01a40eeddbcd62`.
Mount it read-only, verify the app's exact procedure block before dispatch
and keep the original inquiry policy. Window still has no Skill inquiry.
Start from the dependencies and transport in the preceding sections.

```sh
python3 -B "$P/ft25/box_v2.py" "$R" preflight_v2 sources window issuer
python3 -B "$P/ft25/box_v2.py" "$R" registered_ab registered window issuer
python3 -B "$P/ft25/summary.py" "$R" registered_ab
python3 -B "$P/ft25/box_v2.py" "$R" registered_ba registered issuer window
python3 -B "$P/ft25/summary.py" "$R" registered_ba
```

The v2 registered control does not load a candidate. Compare complete
evidence, terminal review and elapsed time for each order before considering
a change. Preserve any tool, budget, answer or route differences. No
retries outside the decision deadline. The new interpreter and synthetic
store for each order constitute independent trials, never continuations.

## Reversed v1 and preflight

[BA receipts](evidence/ft25_v1_ba.json) preserve the second issuer refusal
and the repeated window terminal in 607.26 s. Window's response changed
on the wire. Local comparison found identical proposal and investigation
fields, including confidence, as well as unchanged program and review
gates. The tool evidence differed. Final prefill took 195.38 s for 4,813
tokens and decode took 3.96 s for 14 tokens. No financial correctness or
throughput inference follows. The [counterpart readback](https://github.com/Eysn0130/FundsTrace/blob/6b38d2f2f7802d07f70e3afe10da746139240a47/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
at `6b38d2f2f7802d07f70e3afe10da746139240a47` independently confirms
the AB boundary and missing procedure. The corrected M26 projection
`9e654f75a18b265c6dcdea3eb208ca6a8081d1bf` passed both physical source
checks and `host-inline-v1` assembly of the 1,797-byte block, SHA-256
`0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945`.

## V2 opt-in candidate and experiment order

[Plan and stop conditions](ft25/PLAN.md). The separate Rust package
[ft25-runtime](ft25/engine) imports only the frozen standalone lab library.
Use a separate external target. This VM's release executable hashes to
`2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81`.
Protocol and unit checks are engineering checks only. Real adapter results
remain pending. All tools and the terminal proposal stay under the original
gateway. The Rust service owns no listener, inference endpoint, answers,
workflow rules or application writes. The two extra modes require explicit
selection. Roll back by discarding the private process and using registered.

```sh
export CARGO_TARGET_DIR="$R/ft25/target" CARGO_BUILD_JOBS=1
manifest="$P/ft25/engine/Cargo.toml"
cargo test --release --manifest-path "$manifest" --offline --locked
cargo clippy --release --manifest-path "$manifest" --offline --locked --all-targets -- -D warnings
cargo build --release --manifest-path "$manifest" --offline --locked
sha256sum "$CARGO_TARGET_DIR/release/ft25-runtime"
```

## Registered v2 AB · first corrected observation

Cloud 2 verified BA and the original plan in
[its readback at bba1df3b](https://github.com/Eysn0130/FundsTrace/blob/bba1df3bf5700eb56b19e161b3d168dc2fc402f2/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md).
The [registered AB receipt](evidence/ft25_registered_ab.json) was collected
at `9e654f75a18b265c6dcdea3eb208ca6a8081d1bf`. SHA-256 is
`58fd22e0ab7f5e08814235014280488bb4a2ba3479dc9c9e88bb153de1e80b2b`.
This is the corrected **control**. The separate Rust v2 candidate is
`1ca23a13bce20336ff3c7f56d62d7bd08aabb55b`. The [mixed protocol](ft25/MIXED.md)
was fixed separately at `914880643fb1dcfe8786678d87a712ca79fc9f50`.

| Case | Case wall s | Two-first elapsed s | Chats | Delivered | Product result | Model adoption |
|---|---:|---:|---:|---:|---|---:|
| window | 661.18 | 645.50 | 10 | 8 | Matched investigation, `proof_failed` gate | 0 |
| issuer | 535.04 | 510.53 | 7 | 5 | `native_stream_rejected`, `investigation_reply_invalid` | 0 |

Both registered inputs, first replies including probabilities and confidence,
and both CLI payloads per case matched the archive. The first seven paired
sends matched in each case. The first schema call differed in live ID only.
The first summary in each case had identical arguments but a different
result. Subsequent evidence paths differ. No raw archive stream is available
to explain these differences. There is no identical-history replay of the
two original timeouts, performance claim or financial proof here.

- Window entered its last constrained call with 1,396.30 s remaining. Its
  first chunk arrived in 30.06 s. The last empty progress sample was after
  210 s. First text took 236.63 s. Server time was 236.61 s for 4,829
  uncached prompt tokens and 3.65 s for 13 generated tokens. The product
  withdrew tools and scope, so reuse was correctly zero. The final body
  left 1,156.03 s. No shutdown.
- Issuer's seventh chat had tools and 1,353.53 s left at send. It reused
  6,026 tokens, processed 444 in 20.20 s and generated 140 in 43.28 s.
  Text first appeared at 20.22 s and tool fragments at 54.18 s. The
  25,515-byte response ended with `tool_calls` and DONE, 93 text deltas
  and six tool deltas, with 1,290.03 s remaining. The gateway rejected
  the stream. The second CLI exited 1 and serialization raised ValueError.
  There was no sixth delivery or terminal match. This is compatible with
  the [strict chat terminal reader](../../app/services/official_review_wire.py#L714).
  The v1 observer records no response text or tool arguments. The counts
  alone cannot establish a particular internal rejection branch. Do not
  filter fragments, change investigation policy or retry to obtain a result.

[Separate timing reconciliation](evidence/ft25_registered_first.json) binds
both local application files by SHA-256, charges tokenization inside a tool
only once, and leaves unassigned time visible. The first analysis invocation
used a wrong legacy receipt name. The second caught overlap between tool
and tokenizer timers. Both corrections are limited to the new analysis.
The product now has one matched investigation in two attempts here, with
zero formal writes. Overall process-tree wall was 1,229.03 s including
startup and shutdown, CPU 4,522.69 s, sampled peak RSS 10,849,576 KiB,
no cgroup limit events, OOM or survivors. Use individual times only.

```sh
python3 -B "$P/ft25/box_v2.py" "$R" registered_ab registered window issuer
python3 -B "$P/ft25/summary.py" "$R" registered_ab > "$R/ft25/registered_ab.json"
python3 -B "$P/ft25/crosscheck.py" "$R" registered_ab
```

The command names are for a clean scratch volume. The evidence files
describe the original executions. On a repeat, new PIDs, times, call IDs,
hashes and outcomes can differ. Reverse case order in an independent
process for BA. Do not supply historical model replies or scorer output.

## Reversed registered v2 control

[Cloud 2's first-order verification](https://github.com/Eysn0130/FundsTrace/blob/6e6b976776629b9092f8607c93e6f9be262b4267/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
at `6e6b976776629b9092f8607c93e6f9be262b4267` independently confirms
the proof failure and rejected issuer stream in Cloud 5
`c03aec8838c32b4bc706a906ea11d2dff41778a3`.

The [fresh BA receipt](evidence/ft25_registered_ba.json) has SHA-256
`ef5716055ebaa8ec2c4520b4edf195d134e7b0c35ef792c2bd453766d330a3d1`.
Its checkout was `914880643fb1dcfe8786678d87a712ca79fc9f50`. The
registered code and procedure were unchanged. See the [paired equality
and timing checks](evidence/ft25_orders.json) and [public numerical
summary](evidence/ft25_orders_metrics.json).

| BA case | Case wall s | Two-first elapsed s | Chats | Deliveries | Last prefill s | Last decode s | Outcome |
|---|---:|---:|---:|---:|---:|---:|---|
| issuer | 544.63 | 522.19 | 7 | 5 | 20.21 | 106.80 | Stream rejected |
| window | 638.82 | 623.87 | 10 | 8 | 201.47 | 3.68 | Terminal matched, proof failed |

Both issuer attempts reached the seventh chat with tools still present.
BA delivered 274 text deltas and six tool deltas, 324 generated tokens,
with 1,277.97 s left after the body. Both attempts lost the investigation
at the native reader boundary. The 11 offered tool names agreed. Neither
failure supplied a terminal `lent` record, so `same_grants` is unproven.
No sixth result was delivered. Window BA processed 4,818 tokens after
withdrawal, reused zero and generated 13. It matched AB's recorded blind
proposal, investigation including confidence, review result, proof and
three gate records. Neither case had identical ordered tool evidence in
both runs. There was no deadline shutdown or eligibility change.

All 12 native first replies across the two orders matched their archived
bytes. Each order started two workers per role and reused each case's d1
worker from single to paired. The first seven sends match per case, then
the requests differ. All four observed reviews are in the denominator.
Two matched investigations, two rejections, zero authorized adoptions.
The BA process tree used 1,213.35 s wall, 4,442.68 s CPU, 10,762,524 KiB
sampled peak RSS, with no cgroup limit events, OOM or survivors. The
between-order variation is substantial even before a change. Keep these
as individual observations. A paired elapsed time starts at the original
decision clock. The case wall also charges single-control work, evidence
preparation, lease setup and readback.

```sh
python3 -B "$P/ft25/box_v2.py" "$R" registered_ba registered issuer window
python3 -B "$P/ft25/summary.py" "$R" registered_ba > "$R/ft25/registered_ba.json"
python3 -B "$P/ft25/crosscheck.py" "$R" registered_ab registered_ba
python3 -B "$P/ft25/metrics.py" "$P/evidence/ft25_registered_ab.json" "$P/evidence/ft25_registered_ba.json"
```

## Controller build identity for independent verification

[Cloud 2's public build record](https://github.com/Eysn0130/FundsTrace/blob/ad0f24517340172dd4f3e3fc3231b7e9fe116fb2/research/cloud_2p1/phase2/know_v1/peer_build.json)
was checked byte-for-byte at `ad0f24517340172dd4f3e3fc3231b7e9fe116fb2`.
All 17 controller inputs at M27 and both host files at M29 match this
checkout by Git object ID, length and SHA-256. There are **two different
toolchains**. All Cloud 5 trials use the unchanged 1,155,160-byte binary.
Neither executable is distributed here.

| Build | rustc | Cargo | SHA-256 |
|---|---|---|---|
| Cloud 5 measured | 1.91.1 ed61e7d7e | 1.91.1 ea2d97820 | `2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81` |
| Cloud 2 reported | 1.97.0 2d8144b78 | 1.97.0 c980f4866 | `47f7347597a0af008ffb6533d6f8b7f2316af820aa142578033293a7bb9acbe2` |

[Build inputs](evidence/ft25_build_input.json) include compiler, linker,
C runtime object and 24 exact crate archive digests. The measured ELF
names Rust 1.91.1, LLD 21.1.2 and GCC 14.2.0-19 on Debian 13 x86-64
with glibc 2.41. It embeds absolute dependency and registry source paths.
No single cause can be assigned from these two builds. Keep separate
identities until independently reproduced. Use the
[official Linux toolchain](https://static.rust-lang.org/dist/2025-11-10/channel-rust-1.91.1.toml)
in a private installation. The local rustup manifest gives these xz
SHA-256 digests for `x86_64-unknown-linux-gnu`.

| Component | Archive SHA-256 |
|---|---|
| rustc | `4b4c596fc5268435c310a79c2e231a5a3567572c930ac0740ef9e147e83baf4e` |
| cargo | `8d17d5a4734e684228adee4ea4a75da94eb7f71993804adf29f344709e65fe09` |
| rust-std | `2023ed689529516d7bd5533738ca6d205b2561f8d51947dabeeb39dd51a024c9` |

The [standalone reproduction driver](ft25/rebuild.py) needs Python 3.11+,
Bubblewrap and the public sparse registry cache populated from the engine
lockfile. The 17 sources may be staged independently without a repository.
Set `SOURCE` to the directory containing the outer Cargo.toml and
`ADAPTER` to the directory containing bridge_v2.py and clock_v1.py.
Here they are `$P` and `$P/ft25`. `SYSROOT` is the private 1.91.1 Linux
toolchain directory, containing bin/rustc. Keep output in new scratch
outside the checkout. No pre-existing target or executable enters the
offline builder. All paths in the manifest are virtual mount locations.

```sh
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/Eysn0130/FundsTrace/contents/research/cloud_2p1/phase2/know_v1/peer_build.json?ref=ad0f24517340172dd4f3e3fc3231b7e9fe116fb2' > "$R/ft25/public-peer-build.json"
set -- --source "$SOURCE" --adapter "$ADAPTER" --receipt "$R/ft25/public-peer-build.json" \
  --toolchain "$SYSROOT" --cargo-home "$CARGO_HOME"
python3 -B "$P/ft25/rebuild.py" "$@" | cmp - "$P/evidence/ft25_build_input.json"
python3 -B "$P/ft25/rebuild.py" "$@" --output "$R/ft25/rebuild_a"
```

Without `--output` the command only checks inputs. With it, the driver
assembles just the listed source objects and crate archives, invokes
Cargo offline and hashes the result without launching it. Use a second
empty destination for a repeat. Use `--mode move-source` and
`--mode move-registry` in two more empty destinations to vary one path
at a time. Preserve every receipt. Do not replace an active executable
or infer acceptance from source equality.

## Offline driver v2 · compiler lookup

Use [rebuild_v2.py](ft25/rebuild_v2.py) alongside the original
[rebuild.py](ft25/rebuild.py) with the same positional arguments set
above. Use new destinations. Keep the first failure and its inputs.
[Cloud 2](https://github.com/Eysn0130/FundsTrace/blob/bffa5f94ea8f38a8e8f4f4fcbf179596e73bd732/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
matched all inputs, then failed to link generic-array. The original
namespace omitted Debian's alternatives link. A local, disconnected
before and after probe confirmed that the compiler was absent and
that one virtual link to the already verified compiler resolves it
as GCC 14.2.0. No host configuration directory is shared.

```sh
python3 -B "$P/ft25/rebuild_v2.py" "$@"
for run in a:canonical b:canonical src:move-source reg:move-registry
do
  python3 -B "$P/ft25/rebuild_v2.py" "$@" --mode "${run#*:}" \
    --output "$R/ft25/second_${run%:*}" || exit 1
done
```

The new driver checks the old driver's digest and the complete canonical
input digest before each run. Its public output excludes paths. Compiler
discovery alone does not establish a successful build or byte identity.

## Controlled binary comparisons

Use standalone Rust package `ft25-runtime` 0.2.0 at
`1ca23a13bce20336ff3c7f56d62d7bd08aabb55b`. Its engine lockfile has SHA-256
`123d92510742839f4dadba8c347b9e8e9f7891f01f5a0c2fa56fff0bfa2a2139`.
The [canonical inventory](evidence/ft25_build_input.json) fixes both
manifest inputs, the reviewed peer file inventory, 24 crate archives,
compiler, startup objects and linker. Use the v2 procedure above for the
first four clean builds. On this VM the original driver failed at the
generic-array build script with a missing cc linker, matching the peer's
first failure. V2 exposes one compiler link. Two independent canonical
builds are both 1,155,160 bytes. Both compare byte for byte with the
measured M27 controller. This isolates the mount failure from the
different artifact reported by Cloud 2.

The [compiler and path experiment](ft25/compiler_pair.py) uses a separate
[official distribution](https://static.rust-lang.org/dist/2026-07-09/channel-rust-1.97.0.toml)
for the additional toolchain. Its channel file has SHA-256
`3804d2666f7c12ce64205baa69b6be52f910b45b158091013264beb7aa1de7f5`.
The script verifies length and SHA-256 for each tarball before extraction.
No installer runs. Only a newly copied toolchain enters the offline compiler
comparison. Keep tarballs, licenses, logs and binaries outside Git. For
the same 64-bit GNU Linux target use the same positional arguments and
dedicated scratch as the v2 procedure.

```sh
set -eC
c="$R/ft25/compiler_components"
mkdir "$c"
for component in cargo rustc rust-std
do
  file="$component-1.97.0-x86_64-unknown-linux-gnu.tar.xz"
  curl --proto '=https' --fail "https://static.rust-lang.org/dist/2026-07-09/$file" > "$c/$file"
done
set -- "$@" --components "$c" --previous "$R/ft25" --output "$R/ft25/remap"
python3 -B "$P/ft25/compiler_pair.py" "$@" > "$R/ft25/compiler_report.json"
python3 -B "$P/ft25/compiler_pair.py" "$@" --readback | cmp - "$R/ft25/compiler_report.json"
```

The target, standard release profile, lockfile, source files, one Cargo
job, isolated sparse cache and system linker remain fixed. No network,
existing target or precompiled runtime enters a build. The comparison
uses a new output every time. Tags `src` and `reg` move the respective
root alone. The `compiler` comparison changes the toolchain with the same
canonical mount layout. The two normalized builds per toolchain move every
virtual build root and pass the same pair of rustc `--remap-path-prefix`
flags to map both synthetic roots to the logical label `ft25`. No native
CPU flags, special profile overrides or PATH from the caller are used.
The reader verifies each executable against its original per-build record.

The first path matrix stopped before compilation because the toolchain
and comparison output had the same directory name. The external-output
check refused that attempt. Keep it. The published script uses separate
directories. The [nine build records](evidence/ft25_compiler_pair.json)
bind each result to the exact input set without embedding any local path.
Changing only the toolchain produced a different artifact under the same
canonical layout. Changing only the source or registry location also
changed the bytes. The two normalized roots removed both literal prefixes
but still produced unequal executables with either toolchain.

The [source-root ablation](ft25/source_anchor.py) keeps all the second
layout's mounts and flags except that Cargo sees the first layout's source
root. It recompiles from verified input archives. The
[readback](evidence/ft25_source_anchor.json) compares all 25 library archives
and performs a byte comparison of the linked executables. With the same
arguments as the first four builds, run the following in a separate shell
after the matrix completes.

```sh
set -eC
set -- --source "$SOURCE" --adapter "$ADAPTER" --receipt "$R/ft25/public-peer-build.json" \
  --toolchain "$SYSROOT" --cargo-home "$CARGO_HOME" --previous "$R/ft25" \
  --matrix "$R/ft25/remap" --receipts "$R/ft25/compiler_report.json" --output "$R/ft25/anchor"
python3 -B "$P/ft25/source_anchor.py" "$@" > "$R/ft25/anchored.json"
python3 -B "$P/ft25/source_anchor.py" "$@" --readback | cmp - "$R/ft25/anchored.json"
```

Under both compilers the 23 registry libraries were already byte equal
across the two moved layouts. Only the two local path libraries changed.
Stabilizing the virtual Cargo source root reproduced all 25 libraries
and the entire executable for each respective compiler while moving the
registry, toolchain and target roots. Fix the compiler and the virtual
source layout for independent comparisons. For historical trial identity
use the **canonical** v2 procedure without extra flags. Use a separate
identity for any normalized build.

The layout-controlled 1.97.0 executable has SHA-256
`3023302f5f3f8a0f78ceb1d4498cb02afb636e05201be2ce0bba98503acafb6f`.
It differs from Cloud 2's original 1.97.0 artifact. Compiler release
and source paths each independently affected output here. This does
not identify every input of the peer's original build. No replacement
binary, inference run on a rebuilt binary or semantic credit is implied.

## Reference dispatch results · frozen controller 0.2.0

[Cloud 2](https://github.com/Eysn0130/FundsTrace/blob/e1ba41708706e72b93c6a702727a53771ed61187/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
independently reproduced the exact M27 artifact twice with the v2
procedure. The original peer executable remains separate. These replays
used the initial M27 binary, with the default CPU set throughout.
Collection ran [BA](evidence/ft25_reference_ba.json) at
`c03aec8838c32b4bc706a906ea11d2dff41778a3`, then
[AB](evidence/ft25_reference_ab.json) at
`47d992bf436aeda19dbc4f5c5a070cbac521fce5`. Both ran the same controller,
host checks and review procedure. Compare with the registered run of
the same order. Units are seconds unless specified.

| Order | Input | Registered paired | Reference paired | Full case | Chats / deliveries | Last text begins | Last prefill / decode | After serialization left | Result |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| BA | issuer | 522.19 | 503.85 | 528.00 | 7 / 5 | 20.96 | 20.93 / 49.68 | 1296.37 | Stream rejected |
| BA | window | 623.87 | 625.23 | 640.04 | 10 / 8 | 218.08 | 218.06 / 4.89 | 1175.96 | Terminal, proof failed |
| AB | window | 645.50 | 650.69 | 671.90 | 10 / 8 | 205.37 | 205.35 / 4.97 | 1150.34 | Terminal, vote unmeasured |
| AB | issuer | 510.53 | 475.41 | 502.34 | 7 / 5 | 19.54 | 19.52 / 50.10 | 1324.65 | Stream rejected |

Full case includes the separate single arm. Text time starts at the last
chat POST. The first judges emitted zero tokens. Each paired d1 reused
its case's single worker. Each pair had a distinct d3 and new Qwen worker.
Six launches per order. Both final window requests had zero cache hits,
4,805 and 4,818 new prompt tokens and 16 and 17 generated tokens. The
last observed issuer calls reused 6,024 and 6,026 tokens, processed 443
and 439 new tokens and generated 147 and 162. The issuer reply was
rejected during investigation. No constrained final call followed it.

| Order | Input | Lease wait ns | Pair loads | First HTTP | Tokenize | Tools excluding tokenize | Serialization | Unassigned |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| BA | issuer | 4159 | 11.580 | 22.961 | 0.085 | 1.619 | 0.153 | 5.257 |
| BA | window | 3771 | 14.174 | 16.944 | 0.115 | 2.171 | 0.108 | 6.467 |
| AB | window | 3437 | 14.926 | 21.028 | 0.103 | 2.155 | 0.060 | 6.022 |
| AB | issuer | 4490 | 19.121 | 24.800 | 0.090 | 1.615 | 0.074 | 5.056 |

Each table row is one observation. Host setup and teardown have separate
clock origins. The paired accounting includes the entire host arm, with
chat HTTP in the linked receipts. Unassigned time is a residual.
BA and AB namespace wall times were 1198.92 and 1209.66, CPU 4388.35
and 4387.97, sampled peak tree RSS 10,863,272 and 10,742,812 KiB.
The 78 controller actions per order cost 151.374 and 151.463 ms in all.
No OOM, pressure increments, timeout, cancellation or surviving worker.
No stable tail estimate from two trials per input.

All 12 first replies matched the archive, as did the first seven sends
of each paired arm. Seventh sends for window were at 148.097 and
166.596 versus 663.775 archived. Issuer reached them at 275.760 and
250.378 versus 1065.617. These intervals include the host. Subsequent
request and tool bytes diverged. Offered names matched each registered
control. Issuer's lent list is missing on both sides. The AB window
investigation and review gate reason changed. The first, proof and
program gates stayed unchanged. Two matched investigations in four
opportunities, two invalid replies, no independently settled results,
no adoptions. The registered comparison has the same completion count.
No correctness, speed or adoption credit for a shorter rejected run.

### Privacy and verification

[Publication](ft25/publish_replay.py) reruns the original observer and
checks the private record byte for byte. It replaces every local worker,
CLI, parent, listener and birth identifier with an order-local synthetic
alias after checking the actual processes. The legacy join fields keep
their types and equality relations within the receipt. They cannot locate
a process or be joined across trials. The two additional header fields
are `identity_encoding` and `unprojected_sha256`. Recheck every placement,
post, alias and metric after transformation. The first projection withheld
AB on the new `review_vote_unmeasured` reason. The explicit vocabulary
now preserves that producer reason. No replay or score was changed.

```sh
for f in reference_ba reference_ab
do
  python3 -B "$P/ft25/publish_replay.py" "$R" "$f" | cmp - "$P/evidence/ft25_$f.json"
done
python3 -B "$P/ft25/metrics.py" "$P/evidence/ft25_reference_"*.json
python3 -B "$P/ft25/prefix_times.py" "$P/evidence/ft25_reference_"*.json
```

The first command requires the original local observations. Independent
readers can use the latter two directly on these public artifacts.

## Delivery side record · controller reference orders

The [runtime crosswalk](ft25/INTEROP.md) also covers
[retrieval](ft25/KNOWLEDGE.md). The [public side record](evidence/ft25_delivery_reference.json)
uses the owner's field names and synthetic correlation rule. Each observation
joins to a specific archive digest at `9e08472a3ef4fde3678d97d568b40ffef2abcd27`.
First the [reader](ft25/delivery_join.py) reconciles the six existing
owner histories against the original two public packets and four registered
cases. Then it checks both reference orders against their worker-bound
receipts. It binds each name, call, arguments, result, turn and next POST,
including the observed send time, HTTP status and remaining budget. Only
the two reference orders have new observations here. Cloud 2 separately
[read back these orders](https://github.com/Eysn0130/FundsTrace/blob/71a998d1157255cfc991f8c393a66b4d46405012/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md).

All 26 forwarded results have a following POST. Issuer had no final
proposal. Window's matched terminal lacks an observable parsed verdict.
`proposed` for window and independent `verified` for both remain unknown.
The original tool offer count is unavailable in these reference receipts.
Approval, gate passage and adoption remain absent. The observer cannot
release an answer. Archive and correlation digests are for audit only.

With the original published transport as `TRANSPORT` and a fresh output
file for `HISTORY`, the following needs no live process.

```sh
peer=38c076bca97b85d1b4a059b3c9020944d365daa7
side=research/cloud_2p1/phase2/know_v1/semantic_delivery.json
gh api -H 'Accept: application/vnd.github.raw+json' \
  "repos/Eysn0130/FundsTrace/contents/$side?ref=$peer" > "$HISTORY"
python3 -B "$P/ft25/delivery_join.py" "$HISTORY" "$TRANSPORT" |
  cmp - "$P/evidence/ft25_delivery_reference.json"
```

## First pinned order · two failures

[AB diagnostic](evidence/ft25_pinned_ab_cut.json) SHA-256
`355ffd673fd9a07fe84989e8c91e6e54bbef83d24450d5ee9c662dc849cc5b1a`.
Launcher checkout `7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09`.
Same M27 executable, CLI, synthetic inputs, blind procedure, grants,
four threads and measured budgets as reference AB. Only the Qwen
worker's initial CPU eligibility changes from five to four IDs.
No retuning. The first seven sends in both cases match the archive.
All six first-response bytestrings agree with their originals, including
the single calls. All issued tool names belong to the original offer.
The failed legs have no terminal grant record. Do not infer a match for
that missing field.

| Observed seconds unless noted | Window | Issuer |
| --- | ---: | ---: |
| Case including preparation and readback | 561.720 | 532.453 |
| Preparation / post-lease readback | 4.999 / 0.029 | 11.039 / 0.051 |
| Single HTTP / single cold load | 4.172 / 1.841 | 6.889 / 3.030 |
| Paired product / full arm | 549.66 / 550.555 | 508.87 / 510.980 |
| Lease lock, microseconds | 4 | 6 |
| Paired loads including Qwen / Qwen alone | 12.978 / 12.139 | 17.732 / 15.735 |
| d1 reused process HTTP / d3 HTTP | 4.166 / 12.217 | 6.856 / 17.674 |
| Tokenizer / tools excluding tokenizer | 0.114 / 2.964 | 0.137 / 2.263 |
| Chat HTTP / serialization / unassigned | 512.111 / 0.069 / 5.935 | 460.139 / 0.176 / 6.003 |
| Chat requests / deliveries / server timings | 9 / 7 / 8 | 7 / 5 / 7 |
| Timed prefill tokens / cached / decoded | 5588 / 23833 / 298 | 7081 / 26541 / 478 |
| Timed prefill seconds / decode seconds | 240.866 / 90.370 | 301.498 / 158.509 |
| Last HTTP first text / observed body | 5.983 / 180.753 | 20.895 / 102.158 |
| Seconds left at last send / body / last serialization | 1431.672 / 1250.919 / 1250.389 | 1393.963 / 1291.805 / 1291.237 |
| Terminal / investigation CLI exit / adoption | absent / 1 / 0 | absent / 1 / 0 |

Window's ninth request includes the seventh tool result. The gateway
read **131073 bytes** on a chunked reply at the fixed 131072 byte
[limit](../../app/services/desktop_model_trial.py#L26). The
[bounded read](../../app/services/official_review_gateway.py#L1162)
reports `native_response_over_budget` with `input_over_budget`.
There were 539 observed text events, no tool events and no observed
end marker. Event counts are not token counts. No last-response prefill,
decode, cache or server completion can be established. This is a
reproduction of a size refusal, separate from the original timeouts.
The Rust finish acknowledgment covers only bytes observed. The
application and the frozen observer both rejected the result.

Issuer's final HTTP body has an end marker, 177 text and six tool
events and 227 predicted tokens. Application stage `native_stream_rejected`,
reason `investigation_reply_invalid`. The specific parser line was
unobserved. No call from that rejected stream received authority.
No shutdown timer was observed in either arm. Including the isolation
harness, the order took 1136.366 s wall and 4086.384 CPU seconds.
Six model starts. Sampled process tree peak 10713892 KiB, anonymous
5149552 KiB. Cgroup max events increased by 15374, no OOM or survivor.
File cache also counts in the cgroup. Attribution of all pressure to the
workers would be unwarranted.

Against reference AB, only four of the first seven window tool names,
two argument digests and one result digest matched. Issuer matched
five names, three argument digests and one result digest. No call IDs
matched. Both cases count, neither earns credit. A change in trajectory
or system pressure precludes a causal speed comparison. Keep the
registered serial default.

### Reproduce the rejection

Use the same launch recipe as reference with `pinned_ab pinned window issuer`
as the last four arguments to `box_v2.py`. Keep the failed
`summary.py` observation. On the original isolated run, the
[rejection reader](ft25/rejected.py) requires precisely `incomplete stream`,
reconciles each complete exchange and verifies the bounded prefix,
clock, CLI, exact worker, tool and teardown receipts. It refuses complete
runs. The [projection](ft25/publish_cut.py) replaces local process
identities and marks the prefix explicitly. The [timing join](ft25/cut_phases.py)
needs both original controls. Public-only readers can run the last two
commands. No command repairs a stream or modifies a prior record.

```sh
result="$P/evidence/ft25_pinned_ab_cut.json"
python3 -B "$P/ft25/publish_cut.py" "$R" pinned_ab | cmp - "$result"
python3 -B "$P/ft25/cut_phases.py" "$R" pinned_ab
python3 -B "$P/ft25/metrics.py" "$result"
python3 -B "$P/ft25/prefix_times.py" "$result"
```

## Pinned reverse order and framing controls

[BA](evidence/ft25_pinned_ba.json) SHA-256
`6e3c4646d7a98332058e1f420ccb33c5cac39e5c0b4f7dbad70cdd7e840338f0`.
Launcher checkout `9e08472a3ef4fde3678d97d568b40ffef2abcd27`.
Unchanged M27 build, registered CLI, four-thread Qwen placement and
deadlines. Reproduce with the original launcher arguments
`pinned_ba pinned issuer window`, then use the complete observer,
`publish_replay.py` and `metrics.py`. The [compatibility record](ft25/INTEROP.md)
concerns separate reference runs. Do not alias these pinned attempts to them.

| Seconds unless indicated | Issuer | Window |
| --- | ---: | ---: |
| Case / preparation / post-lease readback | 477.421 / 11.727 / 0.033 | 595.468 / 4.689 / 0.026 |
| Single HTTP / load | 6.566 / 3.904 | 4.332 / 1.985 |
| Paired product / full arm | 453.40 / 455.016 | 582.83 / 584.067 |
| Lease lock, microseconds | 3 | 5 |
| Paired loads / Qwen alone | 12.989 / 11.433 | 15.947 / 14.763 |
| d1 warm HTTP / d3 HTTP | 7.077 / 17.031 | 4.285 / 11.399 |
| Tokenizer / tools excluding tokenizer | 0.088 / 1.712 | 0.096 / 2.136 |
| Chat HTTP / serialization / unassigned | 411.557 / 0.061 / 4.501 | 544.096 / 0.058 / 6.049 |
| Chats / tool deliveries | 7 / 5 | 10 / 8 |
| Prefill tokens / cached / generated | 7096 / 26548 / 361 | 10660 / 28390 / 402 |
| Prefill / decode | 302.669 / 108.756 | 428.500 / 115.462 |
| Last first text / last HTTP | 20.378 / 53.796 | 190.776 / 194.310 |
| Remaining at send / body / serialization | 1400.664 / 1346.868 / 1346.658 | 1412.841 / 1218.531 / 1218.117 |

All six first responses matched. The first seven sends in each paired
arm matched the archive. Compared with reference BA, issuer matched
5/3/1 and window 8/4/2 tool names, argument digests and result digests
at corresponding positions. Zero matching call IDs. Issuer ended at
`native_stream_rejected` with 62 text and six tool events, a complete
stream, no terminal match and `investigation_reply_invalid`. Window
had a matched terminal with `proof_failed`. Its final constrained POST
reused zero tokens and prefilling 4843 tokens took 190.763 s. The first
chunk arrived at 30.068 s. A chunk does not establish first text.

This order took 1104.114 wall and 3998.449 CPU seconds, six model starts,
10869624 KiB sampled tree peak and 5181240 KiB sampled anonymous peak.
No max event, OOM or survivor. The two pinned orders together had
one terminal investigation out of four versus two of four in reference,
zero qualifying adoptions and no independent financial score. Reject
pinned placement as a default. Keep the predeclared comparisons separate.

### Independent synthetic controls

```sh
"$R/ft25/venv/bin/python" -B -m unittest discover -s "$P/ft25" -p test_framing_boundary.py
```

The [11 controls](ft25/test_framing_boundary.py) check pinned gateway,
wire and byte limit sources. A synthetic producer feeds the standard
HTTP reader and product parser. Valid payloads at 131071 and 131072
bytes pass both length and chunk framing. 131073 and 131329 bytes
fail the size gate even if the producer emitted a syntactically
complete answer. A physically interrupted HTTP response, a complete
body lacking its SSE end marker, and mixed text with an ordinary call
fail separately. Simulated time and a synthetic upstream exercise the
original correction code. The approved correction keeps the same
messages and goes from three seconds left to two. A partial body or
timeout receives no retry. Preemption before retry, preemption in
flight and reaching the exact deadline before or after correction all
prevent delivery. No inference or retrospective parser-line attribution
follows from these tests.

### Audit handoff · reference aliases and the bounded observation

Use the [public readback](ft25/INTEROP.md#public-attempt-readback) and
[conformance receipt](evidence/ft25_interop_alias.json). The four exact
reference joins agree with the independent semantic publication. The
partial pinned reply remains unmatched. These checks require no new model
run. A runtime null and business false for verification retain their
producer-specific meanings. Neither licenses a financial conclusion.

### Retrieval compatibility · separate from the registered investigation

See the [optional Rust reader](ft25/INTEROP.md#optional-rust-retrieval-boundary)
and [pinned public tests](ft25/INTEROP.md#independent-public-controls).
They bind request, offers, evidence and current grant at each handoff.
The 18 interchange controls use synthetic workers. No lookup or change to
the measured DSH requests was made. Preserve the partial reply and both
sets of producer observations in the [attempt receipt](evidence/ft25_interop_alias.json).
The [matrix trial](ft25/KNOWLEDGE.md#measured-m27-matrix-reuse--linux-cpu)
measures the isolated embedding path only.

### Equal-width CPU placement and wire observation

The [predeclared comparison](ft25/TOPOLOGY.md) follows both mixed
orders. Before collection, require a published probe receipt
binding both four-CPU masks, the original M27 reference controller,
the new launcher and the gateway observer. Compare the same complete decision protocol
in both directions. Only the inherited CPU set differs. Record the
original parser's branch, including any separate gateway closing stream.
The probe establishes child placement only. Keep the serial default.

### Mixed serial AB · separate M28 observation

[Commands, identity and timings](ft25/MIXED.md#readback-after-the-frozen-observer)
accompany the [first mixed observation](evidence/ft25_mix_serial_ab.json).
The public profile retains all HTTP results, including one issuer refusal.
Five accepted reads differ from six issuer deliveries. Both first-judge
pairs matched original bytes. Window reached a terminal with an unmeasured
vote. Issuer returned a complete mixed stream that was rejected before
the deadline. One of two investigations completed. Both unrelated
foreground citations were correct. The [independent alias check](ft25/INTEROP.md#independent-audit-of-the-public-attempt-receipt)
covers the four reference cases and unmatched partial only. Do not extend
that decision to the mixed runs.

The second mixed position produced a [distinct bounded window
reply](ft25/MIXED.md#resident-ab--second-comparison-position).
The [failure-only reader](ft25/cut_trial.py) records all seven
window deliveries before the cut and five issuer deliveries before
a complete mixed-stream rejection. There were no terminal investigations.
The prefix, final request and remaining time differ from the pinned
window incident. Preserve both. Neither counts as a faster review.

The [resident reverse order](ft25/MIXED.md#resident-ba--third-comparison-position)
records a complete issuer stream rejection and a terminal window
reply that failed proof. The final window request took 232.870 s,
including 227.372 s of native prefill without reuse. No time from
this attempt can be assigned retroactively to the two 1,800 s
development failures.

### Complete mixed series, including the rejected prefix

The [serial BA receipt](evidence/ft25_mix_serial_ba.json) closes
the four M28 positions. See [mixed results and readback](ft25/MIXED.md#serial-ba-and-both-registered-orders).
All 24 first responses matched. The two serial window terminals had
unmeasured votes. Resident AB window was cut at the native response cap.
Resident BA window failed proof. The four issuer streams were rejected.
All eight offers remain in the comparison. No review crossed its gate.

The resident foreground pair required two worker starts per position
versus four. Four of four citations matched per mode. Charged foreground
time fell 75.015 s across both pairs, but first-turn latency and CPU
rose in AB and 4,827 cgroup maximum events occurred in the resident
positions. The ordered investigation inputs diverged at POST eight.
There was one fewer complete investigation in the resident positions.
This is insufficient to recommend residency on this host. No write or
financial score is inferred. Public counterpart review at
`276ae28c834e99c9b66176ec9eb16ddd03d13718` left the earlier handoff
unchanged. Preserve the original 1,800 s failures and alias receipt.

### V4 packed AB · observed parser site

The [first placement receipt](evidence/ft25_topo_packed_ab.json)
and [readback](ft25/TOPOLOGY.md#packed-ab--first-position) locate
a complete issuer reply at line 721 of the verified chat reader.
It raised `TerminalFailure` for text with a non-submission tool,
988,258 ns after entering the parser. Its HTTP transfer took 58.749 s.
Window's last prefill alone took 189.666 s. The parser returned in
0.398 ms and the terminal failed proof. Neither case had a local closing
stream, a write, or a passing gate. The historical timeouts, incomplete
prefixes and earlier uninstrumented rejections retain their original
classifications. Public peer `240fc3e8ed17c11df09b53580471ac7001e5f44f`
acknowledges the preceding mixed comparison and its limitations.

### Clean offline builds for the separate lookup and device experiments

The [release builder](ft25/offline_release.py) reuses the M32 compiler
and registry identities and the M34 compiler mount. It never rebuilds
or installs over an existing measured target. For these new experiments
use the normalized build below in place of the direct development
commands in [KNOWLEDGE.md](ft25/KNOWLEDGE.md) and [WINDOWS.md](WINDOWS.md).
The builds share a read-only toolchain. Each has a private target,
registry, source mount and temporary volume. The builder uses a fresh registry populated
only with the locked archives and index records. It checks for modified
source and a changed registry before running Cargo. The offline namespace
has no host networking. Cargo uses release defaults, the locked manifests,
a single job and explicit path remapping. No optimizing flag is added.

The two virtual source locations inside the namespaces are identical.
Absolute host locations are excluded from the public build record.
The two real source directories, targets, Cargo homes and executable
inodes must differ. Both builds must pass formatting, tests and Clippy,
and their executable bytes must be identical. A new private destination
receives one verified copy with exclusive creation. Any error leaves the
attempt in place. Use a fresh label for a new attempt and an explicit
new source revision for fixes. Neither historical executable identities
nor observed performance can be transferred to a new build.

```sh
export TMPDIR="$R/ft25"
batch=a41629d72f1cb676c07cb4344e80d2dfec427aab
device=877183171a14c60c2d9fcbab887d58d3bb682dfa
build="$P/ft25/offline_release.py"
python3 -B "$P/ft25/test_offline_release.py"
python3 -B "$build" inspect batch "$batch"
python3 -B "$build" inspect device "$device"
```

At this checkpoint, four non-compiling controls passed. The 27 lookup
inputs and 20 device inputs agree with their source revisions. Both
locks retain all 24 exact external packages. The input records hash to
`87f4d460a66bb46fa35bdefc91f33ddb214212a9f25037462ab666d7fb4a0a44`
and `531686439165623c58fddd1affc1998f853ea0c91f683abacc86896ff707e4d5`
respectively. Compilation and binary comparisons remain pending behind
the ordered placement trials. Only while the CPU is idle, run these
separately with the M32 Linux toolchain and an approved private store.

```sh
python3 -B "$build" build batch "$batch" "$R" first
python3 -B "$build" build device "$device" "$R" first
```

### V4 spread AB · second measured refusal

The [second placement receipt](evidence/ft25_topo_spread_ab.json)
and [timings](ft25/TOPOLOGY.md#spread-ab--second-position) show a
second complete issuer stream rejected at line 721. This time the
last decode alone took 73.693 s and the rejecting parse took 1.797 ms.
Window spent 196.127 s in final uncached prefill. A matching terminal
left the vote unmeasured. All first-judge bytes agreed. The last
chat requests differed from packed AB and both case times increased.
Keep these attempts separate and do not promote a layout on the
matched initial prefill alone. Peer `da01526841a7256e99ea59ceef7342cc9da0ed5e`
confirms the earlier packed observation only.

### How to read a published clean pair

Use [release_readback.py](ft25/release_readback.py) from the checkout
containing the sealed sources. Take the expected receipt SHA-256 from
the independently verified branch revision. The reader checks the
canonical file, exact source inventory at the supplied candidate,
lock closure, tool and environment records, target, ordered commands,
two successful exits per command and equal recorded binary identities.
The digest of an unknown file cannot authorize that file.

```sh
reader="$P/ft25/release_readback.py"
python3 -B "$P/ft25/test_release_readback.py"
python3 -B "$reader" "$kind" "$candidate" "$receipt" "$expected"
python3 -B "$reader" "$kind" "$candidate" "$receipt" "$expected" "$R" "$label"
```

Use the last form only with the corresponding retained local build.
It also rechecks the compiler and its tools, two source and registry
copies, six separate directories, the Rust test summaries, both ELF
files and the read-only staged copy. All three executable inodes must
be distinct and their bytes identical. A public-only read has
`local_bytes_compared=false` and null test counts. Neither form runs
the candidate, establishes the historical provenance of a different
executable or grants inference authority. Four synthetic negative and
positive controls passed alongside the four build-input tests.

### V4 spread BA · measured separation of two failures

[Spread BA](ft25/TOPOLOGY.md#spread-ba--third-position) and its
[public rejection record](evidence/ft25_topo_spread_ba_cut.json)
bind seven issuer and eight window parser events to complete replies.
Issuer hit line 721 in 758,570 ns. Window chat nine reached the
131,073-byte prefix at the fixed 131,072-byte cap upstream of the
parser, with 1,199.092 s remaining. There is no completion or speed
credit. The final window request was
`edb7b14b7c2b88a846de64f68812998c0231659a84c1bdd6e1e5691070b86d5d`.
It differs from both pinned AB and mixed resident AB. Each attempt
keeps its own delivery history. Do not backfill the two original
1,800 s timeouts or earlier unknown parser locations. The public
handoff at `0970199c726cd28ba527dc213ff29277414fbf4c` leaves this
runtime boundary intact.

### FT25 typed correlation IDs

The [single-use comparison](ft25/INTEROP.md#single-use-comparison--typed-alias-controls)
adds the semantic owner's public typed controls at
`13d84805bd285594c657edebc9c60ba452b55e75`. The reference joins and
partial rejection still reproduce the original receipt. A malformed
historical value keeps its producer's code. A refused comparison
cannot be reactivated. None of these checks permits a financial write.

### V4 complete · no placement change

[Both orders and final position](ft25/TOPOLOGY.md#placement-decision)
use [packed BA](evidence/ft25_topo_packed_ba_cut.json) as the fourth
archive. The last issuer request
`67582fb9b6425f21068431af1211de3b60f16ddab32228cd4f0f1fa764f08c4d`
produced a complete mixed reply rejected at line 721 in 991,879 ns.
The last window request
`6abb9691125ab3be7d87e126f85e9cbbf42aebd896021eae5526eb82226f559b`
reached the fixed stream cap before parsing, with 1,204.857 s left.
Keep both original timeout records unchanged.

Across eight investigations, 50 results were delivered, four issuer
mixed replies failed, two window streams were bounded and two window
terminals matched. No settlement is established. The original paired
reader plus the final archive pin reproduces the comparison. The peer
handoff at `58725bf31394aabba552bc112a8415a52c972c62` supplied no new
authority for these attempts. Keep all published observations separate
from the owner's independent application checks.

### FT25-INTEROP · real delivery and typed headers

The [measured relay](ft25/KNOWLEDGE.md#v5--actual-cpu-relay-results)
charged all ten b12548 embedding batches. All twelve eligible citations
matched. The final query returned the same native bytes as earlier
queries, but its grant had been withdrawn. The relay withheld the
result. The [typed header results](ft25/INTEROP.md#typed-header-results)
record 99 denials and three compatible synthetic negotiations against
the original M42 library. These records grant no business authority.

### Independently reproduced lookup and policy binaries

The M57 procedure and M59 readback above now have two complete
independent clean pairs. Use these records before either experiment.
Both targets used rustc 1.91.1, Linux x86-64, the normalized release
environment and 24 locked dependencies. All four builds passed
formatting, 11 Rust tests each and Clippy with warnings denied.
All 13 additional build and schedule controls passed. Local readback
checked the separate roots, test summaries and three byte-identical
executable copies per program, including the read-only staged copy.

| Program | Source commit | Bytes | Clean build seconds |
| --- | --- | ---: | ---: |
| [Lookup](evidence/ft25_batch_build.json) | `a41629d72f1cb676c07cb4344e80d2dfec427aab` | 1,184,296 | 34.887 / 36.204 |
| [Device simulation](evidence/ft25_device_build.json) | `877183171a14c60c2d9fcbab887d58d3bb682dfa` | 1,036,288 | 34.739 / 36.442 |

The records use virtual mount names only. Compare the checked-in
digests below before use. Keep each program distinct from M22,
M27 and previous non-normalized binaries. No inference, GPU
dispatch or hardware qualification follows from this build check.

```sh
label=first
reader="$P/ft25/release_readback.py"
kind=batch
candidate=a41629d72f1cb676c07cb4344e80d2dfec427aab
receipt="$P/evidence/ft25_batch_build.json"
expected=e2e0dcbd532fb21090eada02ad35a0c4fac48df86321aec28d9a169b67afdbc7
binary=1c46e3e055b854f1540963ee9fe2f84775d85984384a89d6cf272c4ffae33765
python3 -B "$reader" "$kind" "$candidate" "$receipt" "$expected"
kind=device
candidate=877183171a14c60c2d9fcbab887d58d3bb682dfa
receipt="$P/evidence/ft25_device_build.json"
expected=4049295bbd7643bcfaa1b30779d7769a9841e2d527abe7fe69ad49540dca2d21
binary=04ec4a92d5529fa6ad6d9726fe1bd70f353d609d8680e695053d4e2a47e6891d
python3 -B "$reader" "$kind" "$candidate" "$receipt" "$expected"
```

Add `"$R" "$label"` at the end of each read command for the retained
local checks. In each case require the reported identity to match
the corresponding `binary` value.

The [peer report](https://github.com/Eysn0130/FundsTrace/blob/8755e2e152d35dcb75d79411c78e241449f4a3c7/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
also identifies the M67 placement handoff, verified here at SHA-256
`7f3eaddcf998278744cf42788875029b79444014219573f41a56a8298072c8f1`.
That check relied on the public report only.

### Separate peer transport incident

The [public transport note](https://github.com/Eysn0130/FundsTrace/blob/b85e11fb14fa91341572a7657f2d4d024f2fbe01/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md#original-transport-guard-interruption)
at `b85e11fb14fa91341572a7657f2d4d024f2fbe01` preserves six original
denials involving an exception subclass. The observations report two
first sends and no recorded chat send. The peer's original guard and
all six failures remain binding. The partial transport does not identify
a root cause, delivered review or disposition. Keep it separate from
both 1,800-second histories, issuer mixed replies and bounded stream
prefixes. No replay, subclass normalization, scoring or financial
action in this runtime study.

### V6 retrieval observation

[The measured V6 study](ft25/KNOWLEDGE.md#v6--measured-lookup-packing)
preserved full vector bytes, rival ordering and revocation on 300
synthetic queries, including withdrawals. The end-to-end wall
difference was dominated by unequal cold setup. This is a separate
retrieval result. It supplies no investigation terminal, decision
authority or performance credit on the two historical timeout cases.

### V7 admission and peer follow-up

[The bounded producer](ft25/INTAKE.md#v7-measured-admission)
delivered 8/8 burst lookups versus 0/8 when the full queue refused
them. Index P95 increased. These repeated embedding requests earn
no review or financial credit.

At [the public peer handoff](https://github.com/Eysn0130/FundsTrace/blob/f7e6b4d5920b6ad8b7fc2f55043131be0341e0f8/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md#three-arm-readbacks-after-the-original-refusal)
the peer reported unchanged normalized readbacks across three arms,
23 singles and nine first pairs completed among 24 inputs. Fourteen
paired transports failed before chat. One subsequent investigation
timed out after four chats and two deliveries. The public handoff
still hashes to
`f223b5d5b2a45f54f3b018354d361d49c4b4a560f50852e83f0b4fef9f64b5a4`
at `3ae857afb8ba9647ba188a7b9e72a56849e4e99c`.
Keep those failures separate from the historical timeout pair.
No inspection of withheld inputs, additional replay or business score.

### V8 timing scope and peer readback

[The V8 observer](ft25/DEADLINE.md#v8-measured-deadline-behavior)
separates a host denial from a native timeout and confirmed teardown.
Its deliberate short probes do not exercise or modify the original
1,800-second Harness deadline.

The [peer's updated accounting note](https://github.com/Eysn0130/FundsTrace/blob/a117409a12b7f0dc945ee63a340073dfec6b577c/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md#financial-consistency-of-those-readbacks)
remains at SHA-256
`180f74926ae1a5b72ac16e3a9c862c87db0aca42c1fdb58d4cea6a1f1e8549a5`
at `2a8ecb858a3f9a96bbb68c0a0d3f52ea7d4b0238`. The peer kept two strict payment
refusals per arm and the original failed audit. No runtime timing
resolves those refusals, establishes an adoption or measures a
financial write. These are separate from the public development pair.

The [FT-AUDIT readback](ft25/INTEROP.md#public-attempt-readback)
against the pinned public inputs again matched every byte of
`5c68895fa797bc659a4736a881c5fe27b2963646e99015ba681c9fbadf926b83`.
The independent alias checks returned SHA-256
`33f37cdea3caf074de89a98d023f42eb4cbb678f338508fe85d376208ab0840b`
including newline. This recheck used existing evidence. Both
producers' verification and error fields remain unchanged.
