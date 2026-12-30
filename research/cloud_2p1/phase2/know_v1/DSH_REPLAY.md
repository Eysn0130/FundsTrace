# FT25-DSH-1800 · Cloud 2 replay and independent acceptance

**FT-AUDIT-2-1229** · [Canonical v1 compatibility rules](COMPATIBILITY.md) · [Public attempt vectors](attempt_vectors.json). Use the exact archive and ordered deliveries for the join. Each producer keeps its own opaque alias and measurement status.

**Build update** · [Independent exact reproduction](#independent-byte-comparison) succeeded twice. The earlier mismatch and first link failure remain below. No runtime is selected for business acceptance by this check.

**FT25-INTEROP-2** · [Canonical semantic contract](SEMANTICS.md) · [Public conformance vectors](semantic_vectors.json). Both use the [runtime crosswalk at the public pin](https://github.com/Eysn0130/FundsTrace/blob/06c315989c171a6108a87581f236defe63685b95/research/cloud_ai_runtime/ft25/INTEROP.md). Semantic schema `ft25-semantic/1`, evidence revision `synthetic-interchange-rule/1`. No activation, holdout material or inference authority. Existing receipts and readers stay unchanged.

Source `Eysn0130/FundsTrace@684989fb989ea63aede81f09e6a9888ba464d489`, [transport.json](../transport.json), SHA-256 `7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6`. Exactly two public synthetic **development** failures. Use the archived trace first. No trial, answer file, privilege, live case or external provider is needed.

|case|original UTF-8 bytes|full /v1/systemone SHA-256|chats / results returned|elapsed s|
|---|---:|---|---:|---:|
|window|1297|`ca24d790f473b9e95fc165d7312c664386d44502763e97de2d8732ad64795911`|6 / 4|1801.70|
|issuer|1968|`3c4ba5dbf19a379365449ea0c69ceb6e746f87ca401983b5fabfdcd10a412fad`|4 / 2|1802.88|

## Reconstruct and check without inference

From the pinned source root with the [Phase Two dependencies](../README.md), run the following. Keep the string bytes verbatim. Parsing and reserializing the inner JSON can change the packet. Reconstructed CSVs come from [observe.development](../observe.py) and [fixtures.carriers](../fixtures.py), seed 503174. Use only the two named entries. Their `bodies` in order, `ids` and `manifest` rebuild the original application inputs. Verify every source digest and manifest binding. Never put an answer in a prompt.

```bash
python -B - <<'PY'
import hashlib, json, pathlib
from research.cloud_2p1.phase2 import observe
p = pathlib.Path("research/cloud_2p1/phase2/transport.json")
sha = lambda b: hashlib.sha256(b).hexdigest()
assert sha(p.read_bytes()) == "7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6"
records = json.loads(p.read_bytes())["cases"]
fixtures = observe.development()
for name in ("window", "issuer"):
    r, sample = records[name], fixtures[name]
    assert sample.identity() == r["sources"]
    raw = r["request_json"].encode("utf8")
    assert (len(raw), sha(raw)) == (r["request_bytes"], r["request_sha256"])
    for arm, n in [("single", 1), ("two", 2)]:
        assert [(e["bytes"], e["sha256"]) for e in r[arm]["posts"]
                if e["path"] == "/v1/systemone"] == [(len(raw), sha(raw))] * n
    print(name, len(raw), sha(raw), [sha(b) for b in sample.bodies])
PY
python -B -m research.cloud_2p1.phase2.transport
```

`cases[name].request_json` and `.two.first[role].response_json` are the actual first exchanges. `.two.posts` contains chronological path, send time, body bytes **count** and SHA-256. `.two.review.host` binds the two CLI inputs and remaining SDK/HTTP budgets. `.deliveries` binds each assistant call, arguments and result to a subsequent outbound model-chat ordinal. The raw Qwen transcripts, live worker PIDs, socket headers and secrets are absent. Recreated prompts, tool outputs and workers are reconstructions. Compare hashes and report differences. A send cannot demonstrate that generation finished.

## Authorized isolated reproduction only

Use [linux_pins.json](../linux_pins.json) (SHA-256 `8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51`). Local CPU llama.cpp b12548, parent-owned loopback workers d1-2b and d3-nano on distinct ports, qwen35-9b for DSH. [LinuxReview.run](../linux_review.py) invokes the approved CLI through Node 24.22.3 with permissions, [loopback guard](../loopback.cjs), [transport budget](../review_budget.cjs), DSH 0.2.3-alpha.4 and `--profile fundstrace-review`. Use the application Harness and registered local MCP gate, never a standalone generic chat or replayed verdict. Product Skills enter through `decisions.procedures.block` on a scoped inquiry. The issuer uses `pair-correspondence`. This [window card](../material.py) has no Skill inquiry. No knowledge lookup was lent in these failures.

With the existing verified installation, in an idle isolated store, the original invocation is

```bash
python -B -m research.cloud_2p1.phase2.budget_spec
python -B -u -m research.cloud_2p1.phase2.observe --development window issuer
# Use only the fresh application basename printed above in place of NAME
python -B -m research.cloud_2p1.phase2.transport --store NAME
```

Never pass `--save` on a replay. Report failed attempts too. Single d1 uses a separate lease. In the two-first arm both native judgments receive the same bytes independently. Preserve 0.75, abstention, review eligibility, original evidence and no model writes. Require the question alone for the blind choice, then both raw replies and the independent blind receipt before investigation, scoped MCP results inside the actual model requests and matching host/native terminal evidence. Distinguish an official close from a generated response.

## Timing and business gate

Monotonic seconds from WireLog after lease setup and decision start. Keep the 1800 s overall limit across retries, 180 s first, 360 s blind limits and final-turn reserve. The previous Node 300 s transport issue was addressed separately. Both runs reached `native_http_timeout` on a constrained final request. Neither produced a matched verdict. Wall time includes cancellation and unwind. No acceptance credit.

Cloud 2 independently requires rules first, complete original columns, all payment rivals, full windows including prior funds, exact currencies, same case and revision, stale denial, real durable writes, rollback, repeat, cold read and withdrawal. Speed alone cannot pass. Linux diagnostics confer no production, Windows or business approval.

**Coordination** · `codex/cloud-ai-runtime` at `45d5ddae4a68d3425ce01b1b5a3a8c856db098af` returned GitHub 404 for `research/cloud_ai_runtime/DSH_RUNTIME.md` at 14:57 UTC. No candidate assessed yet. Recheck only the pinned handoff and explicitly identified safe artifacts. Cloud 5 owns the runtime. Append the independent decision here.

## Semantic diagnosis · Cloud 2 v1

[Reconstructed payload and timeline check](timing.py) against the pinned source, [receipt](timing.json) SHA-256 `021bcb27310a1d94037acab90cc070c3c8b1aadef6ff7931a9c0fa3d07ba05a9`. Run `python -B -m research.cloud_2p1.phase2.know_v1.timing`. No inference. Both actual first packets restore to their full physical dossiers. Issuer retains two rivals and 15 columns. Window shows the principal and three debits across ten columns. Its earlier balance is implicit in the first post-balance and credit. The prior posting itself must be checked in the ledger. Both independent blind and subsequent CLI payload hashes match the reconstruction. Only issuer included the signed-off procedure. No offered knowledge tool.

|phase|issuer s|window s|
|---|---:|---:|
|d1 / d3 send|0.207 / 29.856|0.129 / 17.560|
|blind chat|147.848|105.984|
|first investigative chat|319.299|231.829|
|schema returned to model|1066.225|664.445|
|summary returned|1497.061|1025.925|
|second summary / drill returned|—|1260.445 / 1410.492|
|approximate remaining time on final send|302.939|389.508|
|exit|1802.880|1801.700|

The final delivery in each column was already on the constrained turn. The gateway reserves 240 + 180 seconds. Tool-free submission therefore had less than 420 seconds. The first investigation-to-next-tokenize gaps alone were 746.318 and 431.946 seconds. These include possible processing, generation, tool work and orchestration. No isolated latency or cause inside the worker can be recovered. Prior Node failures exited about 308 seconds after the initial investigative chat. Under the corrected transport, both reached the actual decision deadline.

- Issuer sent 44,733 cumulative chat body bytes. The pair of weak first votes and blind vote did not become proof. Schema and summary can locate records. Neither establishes independent reference scope or exclusion of every rival. No `compare_cells`, `same_amount_rivals` or submission was delivered.
- Window sent 56,696 bytes. Two summaries have distinct argument and output hashes. The historical content cannot establish semantic novelty. There was no byte-identical repeated tool invocation, refusal or truncation. The drill yielded no original rows. No balance recount or `route_bounds` return was observed. The blind preference differed from one first judge. A full allocation still needs the earlier balance, each debit, joint bounds and exclusion of missing sources.
- Both investigations spent every executed read on database navigation. The official prompt suggests schema and summary before the case-specific checks. Each send includes prior results. Repeated general guidance and a large schema consume time without satisfying original-cell requirements. Make the exact original and counterexample tools easier to select first. Preserve every option, scope, deadline and proof gate. Measure any change separately. There is no evidence of a verified correction, recovered case or autonomous write here.

### Counterpart baseline cross-check

Read-only [Cloud 5 handoff](https://github.com/Eysn0130/FundsTrace/blob/83b4685b14f5dc3ea4387b7759bbc5822432c629/research/cloud_ai_runtime/DSH_RUNTIME.md) at `83b4685b14f5dc3ea4387b7759bbc5822432c629`, blob `a5e92ad2284f5d50ee6f9c40b370851e5bb25918`. Verified both Git blob identities. Its explicitly linked synthetic baseline matches all 24 sends, both roles per case, six return bindings, host budgets, source identities, outcome and elapsed times. Feed the exact published bytes to [crosscheck.py](crosscheck.py).

```bash
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/Eysn0130/FundsTrace/contents/research/cloud_ai_runtime/evidence/ft25_baseline.json?ref=83b4685b14f5dc3ea4387b7759bbc5822432c629' \
  | python -B -m research.cloud_2p1.phase2.know_v1.crosscheck
```

**Decision at this pin** · Baseline agrees. Both reviews failed to complete. No runtime candidate declared yet. No adoption.

## Cloud 5 v1 control · independent receipt decision

Cloud 2 source `5e1395a5c45507fee9d13d0c808ec65ef10fd45a`. Cloud 5 handoff `9e654f75a18b265c6dcdea3eb208ca6a8081d1bf`, blob `663725a8a40c5b1bad90559e45942ecc970b040d`. Its [preliminary receipt](https://github.com/Eysn0130/FundsTrace/blob/9e654f75a18b265c6dcdea3eb208ca6a8081d1bf/research/cloud_ai_runtime/evidence/ft25_v1_ab.json) SHA-256 `83ef9f0147fb5644deda8755a40db94c06341d7766e293092a3e498baee1fdf9` describes observer `781abcdfc90e3e31bb61e00fec85da95fe5459b1`. Run [the read-only check](peer_control.py) against the public artifact.

```bash
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/Eysn0130/FundsTrace/contents/research/cloud_ai_runtime/evidence/ft25_v1_ab.json?ref=9e654f75a18b265c6dcdea3eb208ca6a8081d1bf' \
  | python -B -m research.cloud_2p1.phase2.know_v1.peer_control
```

The receipt binds six first responses, exact single and paired JSON, all source digests, host inputs, b12548-f8caa5ea3 processes by PID, start tick, port and parent, and the unchanged deadline. This checks reported transport consistency only. The remote worker was not observed from this VM.

|case|first identical sends in two arm|elapsed s|delivery and close|decision|
|---|---:|---:|---|---|
|issuer|4|75.90|one blind chat, zero tools, no investigative hand-in|incomplete. Procedure mismatch on the peer mount. A matched blind result cannot substitute for investigation.|
|window|7|648.11|ten chats, eight results, final balance recount, matched investigation|review_vote_unmeasured. No verified financial authority.|

The window's first schema result matches by name, arguments and result. Its live call ID differs. The next two summaries match by arguments but differ from the archive by result. The fourth drill also has changed arguments. Preserve these differences. Do not infer semantic equivalence, correctness, or an optimization effect from a faster run. No candidate identified at this pin. The local resources tree is `7f5b62511e120cd2758d05a8b5949fd1b8b4224e` and the issuer Skill SHA-256 is `87ea1412c726174e78e920fc3123eed14c552470e115b1727b01a40eeddbcd62`. Retain it. No model write approved.

## BA receipt and v2 scope · Cloud 2

Peer `1ca23a13bce20336ff3c7f56d62d7bd08aabb55b`, handoff blob `a7bc5430528c111821cc497d93fe604653257597`. Cloud 2 `a6e3b7a9bc6f87d03870bf378046a9b2355a6fb1` rechecked the [reversed v1 receipt](https://github.com/Eysn0130/FundsTrace/blob/1ca23a13bce20336ff3c7f56d62d7bd08aabb55b/research/cloud_ai_runtime/evidence/ft25_v1_ba.json) via `peer_control.digest_ok` and `peer_control.observed(..., exact_first=True)` for each original. Git blob `70cd60a558e8cde7e88dbc8c824cf5fa84f32bee`, SHA-256 `cc2ad3b1b88cc3963d50468a73d0eeab66f1eb674d589ff92265f522e4990b6e`. Same four- and seven-send prefixes. Issuer stopped after the blind reply in 83.85 s. Window reached a matched investigation after eight delivered results in 607.26 s, still unmeasured and without a write. Both orders count, including both issuer failures.

At this pin the [v2 plan](https://github.com/Eysn0130/FundsTrace/blob/1ca23a13bce20336ff3c7f56d62d7bd08aabb55b/research/cloud_ai_runtime/ft25/PLAN.md) SHA-256 `95fae2c5d1f1ef73da5d2f6531aafc3097140ff9d14647f5ca22bca6ddd3b2d1` calls for registered, reference and pinned trials. No best candidate established yet. Do not add retrieval, evidence or extra prompts to either original development case. A separate fresh control with case knowledge is a different measurement. Local exact procedure blocks from `decisions.procedures.block` are 1,797 bytes (`0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945`, matches the peer) and 911 bytes (`f49ef4c49274c269f9cb7252e712c0a9424ecf7941bc73e33edf2d503f4bdd82`, import only). Full-window registration still has no Skill.

## Registered public control AB · independent reading

Cloud 2 `50ca63ea081d7e67b8c39ce637c34e211e3ccd57` checked Cloud 5 `c03aec8838c32b4bc706a906ea11d2dff41778a3`, handoff blob `f77b0d38c4a4540386784e592ba1fa7aa5c948b9`. The [registered AB trace](https://github.com/Eysn0130/FundsTrace/blob/c03aec8838c32b4bc706a906ea11d2dff41778a3/research/cloud_ai_runtime/evidence/ft25_registered_ab.json) identifies checkout `9e654f75a18b265c6dcdea3eb208ca6a8081d1bf`, original observer `781abcdfc90e3e31bb61e00fec85da95fe5459b1`, Git blob `64ac4f70f54fa914e97fb6fb82240ca6121dc6f6` and SHA-256 `58fd22e0ab7f5e08814235014280488bb4a2ba3479dc9c9e88bb153de1e80b2b`. Recheck published worker, deadline, send, response and delivery records with the new [reader](peer_registered.py).

```bash
gh api -H 'Accept: application/vnd.github.raw+json' \
  'repos/Eysn0130/FundsTrace/contents/research/cloud_ai_runtime/evidence/ft25_registered_ab.json?ref=c03aec8838c32b4bc706a906ea11d2dff41778a3' \
  | python -B -m research.cloud_2p1.phase2.know_v1.peer_registered registered_ab
```

Both cases use distinct d1 and d3 process identities for the pair. The separate single lease used the same live d1 worker within each case. Both cases match the archived first seven paired-arm sends by path, length and SHA-256, both host inputs and all first replies. The updated issuer Skill is the registered 1,797-byte block. For both cases the first schema result matched the original, its opaque call ID differed, and subsequent results diverged. No duplicate argument digest for the same tool or duplicate result digest within either investigation. Different bytes alone cannot certify distinct financial evidence.

| order | observed investigation | final transport | independent disposition |
|---|---|---|---|
| window | 10 chats, 8 deliveries. Schema, 2 summaries, 4 drills, balance recount. One source read, one citation, zero SQL original reads. | 645.50 s. Largest request 16,784 bytes. Final request 14,949 bytes took 240.27 s. | Matched investigation. Program returned `proof_failed`. No authority to conclude a unique destination or monetary allocation. |
| issuer | 7 chats, 5 deliveries. Schema, 2 summaries, 2 drills. Zero source reads, citations or SQL original reads. | 510.53 s. Final request 20,421 bytes took 63.50 s and returned 93 text and 6 tool deltas. | `native_stream_rejected`, second CLI exit 1. Incomplete, no correction credit. Mixed stream counts cannot establish the exact rejection branch. |

These are cross-checks on peer observations. Both gates stayed closed. No ranking by speed, local replay, verified semantic gain or adoption at this checkpoint. The original timeout record and separate failed v1 controls remain unchanged.

## V2 build identity · no candidate accepted yet

Cloud 2 `6e6b976776629b9092f8607c93e6f9be262b4267`. The [local build receipt](peer_build.json) lists the complete reviewed dependency closure by public ref, Git blob and SHA-256. The controller sources are pinned at `1ca23a13bce20336ff3c7f56d62d7bd08aabb55b`. The two host adapters are pinned at `c03aec8838c32b4bc706a906ea11d2dff41778a3`. All files came from the named FT25 package through read-only GitHub access. No checkout or invocation on the peer machine. Stage only the listed objects, checking each Git blob and digest, under separate private source directories. Use [peer_package.py](peer_package.py) for the expected layout and offline recheck.

```bash
# From the private engine staging root with the locked dependencies cached
CARGO_TARGET_DIR="$PWD/target" CARGO_BUILD_JOBS=1 cargo build --release --locked --offline --manifest-path source/ft25/engine/Cargo.toml
sha256sum target/release/ft25-runtime
# From the repository with the dedicated Linux toolchain
python -B -m research.cloud_2p1.phase2.know_v1.peer_package
```

The independent 1.97.0 Linux build SHA-256 is `47f7347597a0af008ffb6533d6f8b7f2316af820aa142578033293a7bb9acbe2`. The peer advertises `2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81`. The executable embeds local Cargo registry and dependency source paths. This could explain different builds, but the cause is unproved. Exact binary acceptance requires matching bytes or an agreed reproducible build record. A run on this source pin must report its own binary separately. No production authority and no changes to the optimizations.

The separate public [registration receipt](registration.json) records a first 240 s application import timeout, two durable receipts and an isolated recovery with no repeated upload. Four eligible questions, one proved range and one unavailable window. No model calls. The [additional counter checks](outcomes_spec.py) exercise both archived timeout paths under every possible target category, without selecting a label. They reject changed role replies, wrong requests and changed disclosure state. A blind-only reply cannot count as a correction. Distinguish a verifier-bound accepted submission with a gateway close from an actual model POST.

## Interoperability and independent verification

Cloud 2 source `d2ce1d026b3ca3501c253ade19b7f60d1d623866` checked Cloud 5 `47d992bf436aeda19dbc4f5c5a070cbac521fce5`. Public [runtime handoff](https://github.com/Eysn0130/FundsTrace/blob/47d992bf436aeda19dbc4f5c5a070cbac521fce5/research/cloud_ai_runtime/DSH_RUNTIME.md) blob `684b6c723403097a20780c258145efc380106b16`. Public [retrieval boundary](https://github.com/Eysn0130/FundsTrace/blob/47d992bf436aeda19dbc4f5c5a070cbac521fce5/research/cloud_ai_runtime/ft25/KNOWLEDGE.md) blob `7b6642461c26e718f87a792ed0685cd4fb8de7d3`, SHA-256 `c4bc24b7bc1e79d366cd4798fec62bd9aee615df922d36fc11a64cef8eaca63a`. It separates issuance, delivered citations and revoked attempts. It authorizes no adoption. The semantic extension preserves those boundaries without altering either public development packet.

**Reproduction blocked at compiler startup.** The documented verifier at this pin has SHA-256 `f3e530ee09799b82ec297747f5d00a05b7487a48bb5c25259c88109dad069e65`. Ran it unmodified with the separate official Rust 1.91.1 toolchain. Its prebuild output matched the complete published input record byte for byte, SHA-256 `b1ea3bab4766d65628bc59e0aee9d3bd9068cf0c3a2cad66ed11fac6358e6ff8`. This includes all 24 crate archives and the compiler and linker file digests. The first fresh offline canonical build failed while linking the generic-array build script. The `cc` symlink is unresolved under the driver's read-only projection. A separate no-build check using the same system mounts found the underlying compiler executable available and its alternatives link unusable. The initial 1.97.0 binary remains distinct. No modified build, substitution or equivalence credit. Await a published driver revision for an independent check.

**Reversed control.** The public [BA record](https://github.com/Eysn0130/FundsTrace/blob/47d992bf436aeda19dbc4f5c5a070cbac521fce5/research/cloud_ai_runtime/evidence/ft25_registered_ba.json) blob `e633b6415f0db8cfd4afe500aff5b0399f4f78fa`, SHA-256 `ef5716055ebaa8ec2c4520b4edf195d134e7b0c35ef792c2bd453766d330a3d1`, passed the same checks using `peer_registered registered_ba` with the exact file on stdin. Seven sends matched each original prefix. Issuer took 522.19 s, seven chats and five deliveries before stream rejection. Window took 623.87 s, ten chats and eight deliveries, terminal match and failed proof. Both registered orders together give two matched investigations in four opportunities, zero authorized decisions. No submitted criterion or archived run has changed.

### Independent readback at 28e2b28148339d70232860e573f3d1ae88afb02c

[18 prior public expectations](semantic_vectors.json) and [416 additional denials](semantic_checks.json) passed. Three positives required the complete physical and Rust proof twice, then a third live authority and source check. The 15 denials released no monetary fields. The test host is synthetic. No inference or write occurred. The issuer's two equal amounts have different references. The window has both confirmed and unresolved principal. A change of edition, withdrawal on exit, shortened deadline, missing constraint or unsupported capability cannot release the answer.

Run in the same environment as Phase Two with the frozen verifier present. Supply the two public registered JSONs as `AB` and `BA` from the pinned sources below. Run without `--record` to verify the committed receipts.

```sh
python -B -m research.cloud_2p1.phase2.know_v1.semantic_spec
python -B -m research.cloud_2p1.phase2.know_v1.semantic_delivery "$AB" "$BA"
```

[AB](https://github.com/Eysn0130/FundsTrace/blob/c03aec8838c32b4bc706a906ea11d2dff41778a3/research/cloud_ai_runtime/evidence/ft25_registered_ab.json) · [BA](https://github.com/Eysn0130/FundsTrace/blob/47d992bf436aeda19dbc4f5c5a070cbac521fce5/research/cloud_ai_runtime/evidence/ft25_registered_ba.json) · [six public observations](semantic_delivery.json). Both Git objects and both full-file hashes are checked before consuming any event. The archived run exposes the offered names. The peer records expose executed and forwarded calls, plus HTTP status. Neither exposes model cognition. Each chain digest binds every tool, argument, call, result, turn and outbound request digest in order. These are readbacks of producer observations. The raw outbound messages are unavailable for independent reconstruction.

In this table of observations the four semantic flags refer to the **investigation**, with first and blind proposals separate. The two original host timeouts lack an exit field. Both registered issuer streams failed after five deliveries each. Both registered windows matched a terminal response after eight deliveries each. The direct response is bound, the published parsed choice is unknown, the verdict digest is null, and proof failed. Retain null scores. No verified release or adoption. All 100 changed-history challenges failed. The [peer readback](https://github.com/Eysn0130/FundsTrace/blob/7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09/research/cloud_ai_runtime/ft25/readback_v1.py) uses run-relative tool times and decision-relative send times. Review compares the observer's same-clock delta, the actual decision send and consistency across turns. An absolute subtraction of the two origins would be invalid.

### Withdrawal during product use

[Public live checks](semantic_live.py) · [receipt](semantic_live.json). Each of the three positive public vectors passed through the application preview in a separate case. Re-read all four original exports and verified their physical hashes, coverage, complete Rust proofs and independently fixed answers. The Knowledge Review host offered both `knowledge_search` and `wiki_page` in each case. The source was the isolated synthetic FTS5 edition described in [local_library.py](local_library.py). No remote service or external engine was used.

For each of the six tool/case combinations, a positive lookup returned the exact digest-bound hint and zero original citations. The second liveness check in the real `ReviewLibrary.read` withdrew the publication after the lookup and before it could return. All six attempts failed with `stale`. An old grant remained invalid after identical bytes were reactivated. New grants worked until an analysis revision change. All six reads after that change failed. Rolled back each publication, restarted in a new process and rechecked original evidence, empty libraries and zero financial effects. This directly checks the product's review tool boundary. No claim of model delivery, vector caching, approval or adoption.

Reproduce with `python -B -m research.cloud_2p1.phase2.know_v1.semantic_live` in the Phase Two environment. This creates a new isolated application and compares its result to the receipt. It does not need a study input or answer key.

## Independent byte comparison

Cloud 2 at `38c076bca97b85d1b4a059b3c9020944d365daa7` used the unmodified [v2 driver](https://github.com/Eysn0130/FundsTrace/blob/7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09/research/cloud_ai_runtime/ft25/rebuild_v2.py) and its v1 companion at `7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09`. Read the [public input and invocation](https://github.com/Eysn0130/FundsTrace/blob/7df574cd21ac7af0c09dc2c1f55e9cd3bd833d09/research/cloud_ai_runtime/DSH_RUNTIME.md), [original identity](peer_build.json) and [independent receipt](peer_reproduction.json). Two canonical offline builds in distinct fresh outputs using Rust 1.91.1 yielded identical files of 1,155,160 bytes with SHA-256 `2f4194751c8ae261f007314c2690cb1cf4a13582d257da90c301057d763b9f81`. The driver input record matched the original canonical input. Its no-build probe found the compiler absent before the virtual link and GCC 14.2.0 afterwards. Compared both stdout receipts to the corresponding files, verified SHA-256 and compared every byte directly. The [local check](peer_recheck.py) rejects a shared inode or drift in the drivers, input, prior record, size, permissions or output. Neither executable was launched by these checks.

```sh
set -- --source "$SOURCE" --adapter "$ADAPTER" --receipt "$PEER_BUILD" \
  --toolchain "$SYSROOT" --cargo-home "$CARGO_HOME"
python3 -B "$DRIVER" "$@"
for run in first repeat
do
  python3 -B "$DRIVER" "$@" --output "$DEST/$run" > "$DEST/$run.json" || exit 1
  cmp "$DEST/$run/receipt.json" "$DEST/$run.json" || exit 1
done
cmp "$DEST/first/build/target/release/ft25-runtime" "$DEST/repeat/build/target/release/ft25-runtime"
```

This resolves byte identity for this specific offline build. It leaves both the original 1.97.0 mismatch and running binaries untouched. Use the exact verified artifact only for any later eligible pinned experiment. Timing, delivery, correctness, adoption and production remain separate gates.

### Reference dispatch readback · no deployment approval

Cloud 2 at `37b7d0159271bc75d004e15be00cf6f5ffc36570` checked [Cloud 5's handoff](https://github.com/Eysn0130/FundsTrace/blob/9e08472a3ef4fde3678d97d568b40ffef2abcd27/research/cloud_ai_runtime/DSH_RUNTIME.md), [reference AB](https://github.com/Eysn0130/FundsTrace/blob/9e08472a3ef4fde3678d97d568b40ffef2abcd27/research/cloud_ai_runtime/evidence/ft25_reference_ab.json) and [reference BA](https://github.com/Eysn0130/FundsTrace/blob/9e08472a3ef4fde3678d97d568b40ffef2abcd27/research/cloud_ai_runtime/evidence/ft25_reference_ba.json) at `9e08472a3ef4fde3678d97d568b40ffef2abcd27`. INTEROP.md and KNOWLEDGE.md match the prior pins. Both receipts use synthetic order-local aliases. Their equality relations, provider roles and placement match the sends. The first-answer hashes match in all 12 comparisons. Cloud 2 observed no new process on the peer.

|Order|Domain|Registered → reference paired seconds|Chats / deliveries|Matching tool names / arguments / results|Decision|
|---|---|---:|---:|---:|---|
|AB|Same payment|510.53 → 475.41|7 / 5|5 / 3 / 1|Stream rejected|
|BA|Same payment|522.19 → 503.85|7 / 5|5 / 3 / 1|Stream rejected|
|AB|Tracing|645.50 → 650.69|10 / 8|8 / 4 / 2|Terminal matched, vote unmeasured|
|BA|Tracing|623.87 → 625.23|10 / 8|8 / 4 / 2|Terminal matched, proof failed|

Every comparison used the same order and exact input. First seven sends identical to the archived prefix in all four cases. Zero duplicate request/result digests within any one tool sequence. A shared tool name does not prove identical work. Opaque call identifiers differed on every comparison. Digest differences alone cannot determine whether the content was substantively different. Only the window reached a direct source read. No dispatched reference has verified a financial decision or earned adoption. Shorter issuer runs ended with rejected replies. The peer had no selected runtime at this pin. Keep the fresh comparison separate.

Use the two linked reference JSONs as `REF_AB`, `REF_BA` and the unchanged registered controls above. Full hashes and separate gate reasons are in the [public observations](reference_readback.json).

```sh
python -B -m research.cloud_2p1.phase2.know_v1.peer_reference "$REF_AB" "$REF_BA" "$AB" "$BA"
```

## Right and wrong physical columns

Run `python -B -m research.cloud_2p1.phase2.know_v1.physical_tools` for the public [column probe](physical_tools.json). The initial sample covers three of sixteen data rows. The two candidate columns agree until physical row 17. One case reverses their positions, then a third makes every cell identical. Both complete currency histories are recomputed independently with exact decimal balances. The proof selects only the column consistent with all movements in the first two cases and retains both candidates in the third.

The actual application preview, queue, scoped review wrappers and evidence readers return distinct findings for each requested column, including the identical control. The comparison reports the right difference count and row. The tail read cites the requested header and original cell. A retired read fails. Distinct hashes establish neither financial correctness nor that a model consumed a result. This is a direct tool exercise with zero model calls, imports or adoptions.

## Four public attempt joins

[Golden expectations](attempt_vectors.json) fixed at `3fb191d582963db176d321632a72c52b96eb6954` · [readback](attempt_checks.json) · [compatibility rules](COMPATIBILITY.md). Keep the two original readers. Obtain the [runtime side record](https://github.com/Eysn0130/FundsTrace/blob/bf671882bfe05ed536364ad8b1a8793dc293a8b9/research/cloud_ai_runtime/evidence/ft25_delivery_reference.json) as `SIDE`. Use the public reference and registered files above with their original digests. No execution of peer code or model required.

```sh
python -B -m research.cloud_2p1.phase2.know_v1.attempt_spec "$SIDE" "$REF_AB" "$REF_BA" "$AB" "$BA"
```

The four observation pairs have eight separate synthetic aliases and 26 ordered deliveries. Each matched the exact input, archive, revision, arm, order and tool chain. The compatibility reader preserves business verification false, runtime verification null and measured financial write null. Both issuer streams were rejected. The two matched window terminals ended at an unmeasured vote and a failed proof respectively. No adoption in any archive and no financial inference. Test coverage includes all 24 fixed join examples, 11 negotiation cases per domain, 288 additional denials per producer and six changes during use.

## Pinned placement · independent business decision

**Reject pinned placement for acceptance.** All four paired attempts match their original first seven sends. All twelve first responses including single calls match the originals. The pinned orders have one terminal investigation out of four and 25 forwarded results. Reference has two out of four and 26. Neither passed a business gate. Each reported zero adoptions. There is no measured application write or replacement financial score. Preserve the two original `native_http_timeout` events on their original denominator. A shorter rejected response earns no gain.

| Order and domain | Paired seconds | Delivered | Direct source reads | Terminal and disposition |
| --- | ---: | ---: | ---: | --- |
| AB window | 549.66 | 7 | 2 | No terminal. Bounded stream rejected after 131073 bytes. |
| AB issuer | 508.87 | 5 | 0 | Complete stream rejected, no terminal. |
| BA issuer | 453.40 | 5 | 0 | Complete stream rejected, no terminal. |
| BA window | 582.83 | 8 | 1 | Terminal matched. Program proof failed. |

The AB window received a final POST with the seventh result. The product's bounded read stops at the 131072-byte limit plus one. The prefix and chunk hashes agree. There is no final body hash or observed completion. About 1251 seconds remained. The gate reason `input_over_budget` accompanies `native_response_over_budget`. The issuer streams have end markers, text and tool events. Those events alone cannot identify the parser line or establish a usable call. Neither issuer investigation proves or excludes a transfer. Neither window resolves mixed funds. See [AB](pinned_cut.json) and [BA](pinned_reverse.json) for stage, arm, input, chain and approval checks.

Use the [bounded AB receipt](https://github.com/Eysn0130/FundsTrace/blob/bf671882bfe05ed536364ad8b1a8793dc293a8b9/research/cloud_ai_runtime/evidence/ft25_pinned_ab_cut.json) and [reverse BA receipt](https://github.com/Eysn0130/FundsTrace/blob/73564753654f16703639d837d27de3fbe39d462a/research/cloud_ai_runtime/evidence/ft25_pinned_ba.json) as `CUT` and `PIN_BA`. Both readers check their Git blobs and SHA-256 values. Preserve the omitted terminal record on the rejected AB attempts. The [peer clarification](https://github.com/Eysn0130/FundsTrace/blob/73564753654f16703639d837d27de3fbe39d462a/research/cloud_ai_runtime/ft25/INTEROP.md) agrees on separate aliases and nullable measurements. Keep these pinned attempts outside the four reference joins.

```sh
python -B -m research.cloud_2p1.phase2.know_v1.pinned_cut "$CUT" "$REF_AB"
python -B -m research.cloud_2p1.phase2.know_v1.pinned_reverse "$PIN_BA" "$REF_BA" "$CUT" "$REF_AB"
```

This compares published synthetic observations. This branch independently verified the exact executable bytes. It has yet to invoke a selected runtime treatment on fresh controls. A rejected order is ineligible for selection.

## Verbatim public application exercise

The separate [native application protocol](RAW_PROTOCOL.md) completed two public development cases per domain. [Application counts](raw_summary.json) and [integrity checks](raw_checks.json) contain no individual postings. Each supported decision required the real scoped application path, readback, rollback, stale denial, idempotence, restart, withdrawal and empty read. Each unresolved decision retained uncertainty. No inference, manual confirmation or model-write credit. These six comprise a development exercise only. They remain separate from the original 127 and all blinded comparisons.

| Domain | Correct supported writes | Correctly withheld | Physical rows registered | Sources withdrawn |
| --- | ---: | ---: | ---: | ---: |
| Import | 1 of 1 | 1 of 1 | 10 | 1 |
| Same payment | 1 of 1 | 1 of 1 | 6 | 4 |
| Tracing | 1 of 1 | 1 of 1 | 8 | 2 |

No wrong adoptions, precision errors, incorrect folds or exclusions, duplicate or lost payments, incorrect intervals or avoidable abstentions were observed. The uncertain import never committed a source. Its withdrawal count must be zero. The issuer rival and the feasible allocations with prior funds remained in scope. 210 inadmissible changes were rejected. Of these, 85 directly changed financial counts or precision and were independently caught by the original financial scorer.

Follow [RAW_PROTOCOL.md](RAW_PROTOCOL.md) in a fresh isolated scratch application and use the returned local label as `RUN`. Keep the detailed ledger local. The first command below verifies the summary alone. The second rechecks every preserved application stage against the public summary. The final two require a fresh local development receipt and exercise the complete mutation checks.

```sh
python -B -m research.cloud_2p1.phase2.know_v1.raw_summary
python -B -m research.cloud_2p1.phase2.know_v1.raw_summary --application "$RUN"
python -B -m research.cloud_2p1.phase2.know_v1.raw_assess --record "$RUN"
python -B -m research.cloud_2p1.phase2.know_v1.raw_integrity
```

## Independent check of the runtime alias receipt

At public runtime revision `593ed2b1009d2ccc1ba02519c80175523cc5c8f3`, set `ALIAS` to the published `research/cloud_ai_runtime/evidence/ft25_interop_alias.json`. Keep the six other public files from the two commands above. Read the [canonical compatibility rules](COMPATIBILITY.md) before joining attempts.

```sh
python -B -m research.cloud_2p1.phase2.know_v1.alias_readback "$ALIAS" "$SIDE" "$REF_AB" "$REF_BA" "$AB" "$BA" "$CUT"
```

[Independent comparison](alias_readback.json) re-derived every field from the fixed producer and control files, including the business result at `5e340615b0d8a7862d142f1cab2000f64ae70d12`. All four ordered references, 26 deliveries and eight opaque producer IDs agree. All four runtime verification values remain unknown. All four business values remain unverified. Only the BA window has an explicit failed proof. The other three preserve the reasons in the original receipts. There are zero recorded adoptions. No financial write was measured. The pinned AB window shares its input with both reference windows. Even with the same order as reference AB, its distinct archive and incomplete stream leave it unmatched. The additional 212 mutation denials include reversed and repeated observations and false certainty on the partial reply.

This comparison required no inference. Keep build identity, launcher placement and actual model invocation separate. An embedding or child placement probe has no business authority. Selection remains open for a different fully measured runtime. The original 1800-second budget and negative decision on the published pinned results stand.

The [knowledge transfer publication profile](TRANSFER.md) binds the independent application exercise separately. Its catalog checks and any subsequent product writes confer no DSH credit.

## Application boundary and acceptance

[Application review](INTEGRATION.md) maps the real entry points, calibration and model switches, source and revision checks, stale import recovery, physical-tail counterexample and minimum integration tests. [Native acceptance](ACCEPTANCE.md) separates the six new application controls and their real inference measurements from the public development evidence. Preserve both trial locks. Keep the four reference matches, the unmatched bounded reply and all new mixed workload observations in their own attempt sets. No schema match, build, request delivery, tool response or terminal statement by itself authorizes a write.

## Follow-up receipt for the original blind comparison

The [supplementary reader](BLIND_EVIDENCE.md) protects the original three-arm comparison under the current publication limits. The three public controls preserve both 1800-second failures, six tool deliveries and no accepted review. Neither their terminal status nor the new reducer supplies a financial outcome. The original disclosure barrier remains in force.

The public runtime handoff at `be635eceaa7f22bb86bb309932c94c604f8e46a1` now reports another distinct resident BA attempt. Its issuer stream was rejected. Its terminal window failed proof. The reported final window request took 232.870 seconds including 227.372 seconds of native prefill without reuse. These timings belong solely to that later request. No change to the historical timeouts, producer aliases, four reference joins or candidate decision.

## Transfer to unseen institutions

The independent [plan](transfer_plan.json) was published at `1f3567adcedbe3bc7e72b5981d1c2a930252b951`. All four application stages completed before the [observation commitments](transfer_observations.json) were published and remotely verified at `9bd04c1a44c9dbbc0cb4650a777e71771b60f58b`. Only then did `python -B -m research.cloud_2p1.phase2.know_v1.transfer_score --record` compare against independent synthetic truth. The [metrics](transfer_metrics.json) can be rechecked with the same module without arguments and the retained isolated archive.

**Twenty-four institutions were unseen.** The value 51 counts distinct institutions across discovery, open validation and the unseen study together. No institution overlaps splits. All use one declared synthetic interchange family. This tests generalization to institutions within that family, with no claim about other formats or real banks.

| Decision | Positions | Baseline admitted | Correct additional | Contradiction | Missing evidence | Incompatible | Registered rows | Sources withdrawn |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Direction | 8 | 0 | 2 | 3 | 1 | 2 | 32 | 2 |
| Same payment | 8 | 0 | 2 | 3 | 2 | 1 | 7 | 4 |
| Trace window | 8 | 0 | 2 | 3 | 2 | 1 | 10 | 2 |

The original layout reader recognized no region in this family. The independently reviewed synthetic edition supported six exact decisions, all completed through the product. Eighteen cases had no financial write. Their categories describe why the rule cannot settle them. None establishes a negative payment or a zero transfer. No avoidable abstention, incorrect amount, false adoption, lost or duplicated payment, wrong identity, fold, allocation or excluded rival was reported. Cold reads, repeat, source withdrawal and final emptiness were checked separately. No model, user choice or live promotion was used.

Keep the [127-position results](CENSUS.md) and [four original unit discrepancies](UNIT_SCOPE.md) separate. The public runtime handoff at `8e4085354b025aa072a9cef6fa719151caef6cee` retains all eight mixed observations. It reports four rejected issuer streams and no passed review gate. Investigation inputs diverged at the eighth post and residency lost one complete investigation. That comparison gives no new approval for an inference treatment.

## Independent checks of ledger certainty

* [Missing currency](UNIT_SCOPE.md) records four unbound payment units in the original withheld set. The intake adapter, its [separate safety study](CURRENCY_TRIAL.md) and the actual [in-use retirement](currency_cancel.json) cannot change the earlier scores.
* [Subset exposure](EXPOSURE.md) verifies the earlier balance and every debit for the 21 supported windows. In the three priority windows, none of six matching subsets forced attribution of the full incoming amount. Four can be completely funded from the earlier balance. Preserve interval evidence without a selected destination.

The public runtime report at `ef66686599a3cb10ad53ee859990152181637f7e` adds a distinct packed AB attempt. It identifies a completed issuer transfer followed by a parser refusal of text with a non-submission tool. The window produced a terminal with a failed proof. This is a new observation with no passing gate. The measured parser intervals apply only to that attempt. Preserve the original timeouts, opaque aliases and incomplete histories independently.

## Explicit-unit application check

The [six-position study](CURRENCY_TRIAL.md) closed its [observations](currency_observations.json) at `9988890fdc3bd612dc63c6f6e5ff4148c1783bef`. The [independent comparison](currency_metrics.json) followed remote verification. One reciprocal fold retained its unpaired competitor. One CNY and USD near-match retained two separate payments. Five physical observations were checked over four registered sources. Three observations survived the respective first removals as expected. The four missing or incompatible unit challenges stopped before any preview. A refusal gives no evidence of the absent currency.

All four registered sources were withdrawn and all six cases had an empty final read. Zero comparison errors in this study. The earlier four defaulted currency entries remain unresolved in the original ledger evidence. No inference, change to any frozen score or production activation.

[Competing direction columns](FLAG_SCOPE.md) adds a separate open diagnostic. The native preview stored column 3 even though the written opening movements contradict that column on both initial rows. The competing column contradicts the last physical row. No payment was posted in this diagnostic. Keep the earlier 16-row unseen-tail example and the original 240 s import recovery unchanged.

## Runtime report check · spread AB and BA

Read the [public handoff](https://github.com/Eysn0130/FundsTrace/blob/dc2ec1bf6f669718e465ff3590878b150c796e4c/research/cloud_ai_runtime/DSH_RUNTIME.md) at `dc2ec1bf6f669718e465ff3590878b150c796e4c`. Verified Git blob `e129aa8b5f7771384a58d8f0d54a6c54e639679b`, SHA-256 `f8b2767d9c42c5cf6a504e127ed5cd2246a98fb99e8a32eda1f0deaf476c0b47`. Business source at inspection was `0970199c726cd28ba527dc213ff29277414fbf4c`. This is a report-level review. No new inference, raw archive access, build or runtime diagnosis here.

* Spread AB reports a complete issuer reply refused by the parser. Window matched a terminal with an unmeasured vote. Neither establishes a verified business answer.
* Spread BA reports a complete issuer reply refused at the parser. Window chat nine hit the 131,072-byte cap at 131,073 bytes before parsing with 1,199.092 s remaining. The reported request SHA-256 `edb7b14b7c2b88a846de64f68812998c0231659a84c1bdd6e1e5691070b86d5d` does not belong to the historical development pair.

No verified resolution, independent application adoption or basis for promotion follows from either order. Keep both attempts outside the original four-attempt comparison with eight aliases and the original 1,800 s timeout pair. Neither converts an unknown into a failed proof. The clean build checks and actual invocation remain separate.

### Correlation value types · additional FT25 v1 checks

Use [TypedComparison](attempt_input.py) at the optional input boundary of [the same crosswalk](COMPATIBILITY.md). The [additional vectors](alias_vectors.json) are public. No change to the original schemas, producer records, parser, consumer or four joined histories.

A well-formed JSON array or object in `correlation_id` is a present invalid ID. The original join tried to use it as a set key and caught the type error as `malformed`. The v1 header reader already classified it as `unsupported_scope`. Both refused release. The typed boundary now checks the field before indexing, under the same single-use authority. Missing IDs yield `missing_constraint`. Invalid IDs never become aliases. A revoked grant is still refused first. A late change invalidates the read.

With the five public files under [Four public attempt joins](#four-public-attempt-joins), run

```sh
python -B -m research.cloud_2p1.phase2.know_v1.attempt_input_spec "$SIDE" "$REF_AB" "$REF_BA" "$AB" "$BA"
```

All four positive outputs match the prior receipt. The test reproduces 16 historical container refusals, checks all 88 typed alias and 33 header refusals, three invalidations and 108 reuse refusals. The counts cover overlapping controls. The [vector bytes](alias_vectors.json) hash to `2d9d2ae9158dd390da1f581baaaa542b6c51c05d53447055c234e1096d58f7e5`. Measured financial write remains null.

## Whole-column application check

[Public safety exercise](flag_public.json) · [reproduction and independent study](FLAG_TRIAL.md) · [stock preview evidence](FLAG_SCOPE.md)

In four disposable public cases, one cancelled permission and one contradiction stopped before registration. The two unchanged native decisions selected opposite physical columns and registered 52 exact payments. Both withdrawal rollbacks restored all rows. Both cold reads, repeated commits, stale denials and removals verified. All four cases were empty on the final restart. The separate reader rejected 57 changes to the saved observations. This open check cannot certify a new layout or contribute a model gain.

### V4 final public report

[Public runtime handoff](https://github.com/Eysn0130/FundsTrace/blob/c0b38d56626bdfb8a743655de7a84b64f01fabd0/research/cloud_ai_runtime/DSH_RUNTIME.md) at `c0b38d56626bdfb8a743655de7a84b64f01fabd0`, Git blob `0235f764bbac69c6c09de594d8daf7d4cd9e72f2`, SHA-256 `7f3eaddcf998278744cf42788875029b79444014219573f41a56a8298072c8f1`. Business source at inspection was `58725bf31394aabba552bc112a8415a52c972c62`.

Across the two placements and two orders the peer reports eight investigations and 50 result deliveries. Four issuer replies were rejected. Two window streams reached the cap. Two window terminals matched. There is no demonstrated settlement. Final packed BA reports a 991,879 ns parser refusal for issuer request `67582fb9b6425f21068431af1211de3b60f16ddab32228cd4f0f1fa764f08c4d`. Window request `6abb9691125ab3be7d87e126f85e9cbbf42aebd896021eae5526eb82226f559b` was bounded upstream with 1,204.857 s remaining.

No change of placement qualifies on this evidence. This review used the public report only. It neither reran the peer's investigation nor attributed a new cause to the original two deadlines. Do not pool these attempts with the registered review, the four historical alias joins or a financial adoption.

## Byte-for-byte historical replay

At business source `8755e2e152d35dcb75d79411c78e241449f4a3c7`, the full `python -B -m research.cloud_2p1.verify --check` run exited zero. The new cloud-local receipt, published evidence and [prior preserved evidence](../../evidence.json) at `53e757aacd565097c9736a8427621f932a6ffa74` match across all 223,562 bytes. File SHA-256 `61d53e53377479a7edbba3ed8b763f6b5f98273f1c5d7df5f0dfad528a6b8977`, sealed body digest `0597711031a61658e5908ceb2291157b24c8a211877e395ec6a9677570d4d645`.

| Domain | Initial | Additional | Frozen application completions | Additional supported by proof | [Candidate completions](CENSUS.md) |
|---|---:|---:|---:|---:|---:|
| Import | 12 | 24 | 0 | 2 + 12 | 14 |
| Same payment | 12 | 32 | 2 | 0 + 16 | 18 |
| Tracing | 15 | 32 | 18 | 0 + 3 | 21 |
| Total | 39 | 88 | 20 | 33 | 53 |

For each initial population take the set difference of `proof_only.candidate` and `application_rules.ids`. For the additional population use `proof_only` minus `application_complete`. Keep all 74 unresolved positions. A proof is counted as a new completion only through the separate verified application campaign. Keep the [explicit-unit discrepancies](UNIT_SCOPE.md) and 18 separate trace inventory checks visible. The historical replay supplies no live model credit.

## Independent directional results

The [ten-position plan](flag_plan.json) was verified remotely at `58725bf31394aabba552bc112a8415a52c972c62`. The [digest receipt](flag_observations.json) was verified remotely at `927bcb7b4781395845c1478e5f882abfdc333ea8` before scoring. The [comparison](flag_metrics.json) checked the independent signed events for four complete applications and six distinct refusal tests.

Both physical choices worked in each row order. The four autonomous stock decisions accounted for 130 exact source movements in total. The six incompatible inputs stopped before upload. The four real source operations were retired and all ten cases passed the last empty restart. Zero measured errors in this study. The additional guard is a veto, so these four successful native decisions supply **no incremental mapping or model credit**. This result establishes coverage of the registered two-flag format only. Keep the earlier unsafe previews and original 127-position results unchanged.

## Original transport guard interruption

The model measurement process recorded all 24 positions. Before the first tracing application, the original single comparator rejected a paired transport under the exact-name failure guard in [seal.py](../seal.py). This happened before a financial attempt for that store. The first two application stores completed their independent fourth reads. The original denial stays binding.

[Transport commitments](transport_incident.json) pin the complete observation bytes, design and pre-inference rules. A read-only pass through the original verification path reproduced six such denials. The observer records the concrete exception type. In the application, model_runtime.Unavailable derives from desktop_model_trial.ProviderError. The original verifier lists only the base class and two other names. The affected measurements report review_unavailable, two system-one sends and no recorded chat send. The stage is the gateway's initial review state. It cannot establish a specific cause, judge answer, delivered review, proof or adoption.

Keep the original records and scores sealed. The follow-up may retain these events solely as failures with zero decision authority. It must validate the original class hierarchy, replay the old denial and check the exact partial evidence, full population and every untouched record before any independent financial exercise. No retry of a model or of a completed application. No raw publication, key access, changed threshold or replacement of the original scorer.

See the [supplementary protocol](INCIDENT.md) for the exact guard reproducer, recovery sequence and publication boundary. Every original refusal remains binding.

## Three-arm readbacks after the original refusal

[Protocol and separation](INCIDENT.md) · [Commitments](incident_commitments.json) · [Measured differences](incident_totals.json) · [Ledger check](INCIDENT_LEDGER.md).

The digest receipt at `b9248ef4ab3fdddb47f2065f8e834ca785aab289` preceded the label-free comparison. The two original model-arm application commands stopped at the first tracing registration. The separate follow-up used only the 16 untouched tracing applications. There were 56 completed original applications and 16 separate completions, 72 fourth reads in nine independent stores. The two stopped stores earned no credit. All 24 normalized results matched across all three arms.

| Domain | Inputs | Rule actions in each arm | Withheld in each arm | Single responses | Complete first pairs | Further actions from single or 2+1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Import | 8 | 4 | 4 | 8 | 8 | 0 |
| Same payment | 8 | 4 | 4 | 8 | 0 | 0 |
| Tracing | 8 | 4 | 4 | 7 | 1 | 0 |

* The eight import pairs agreed and passed the first gate. No review was routed. There was one program refusal. Agreement is no independent test of correctness.
* Each paired payment attempt recorded two first sends, one partial transport and the deadline flag before any chat. None furnished a pair for assessment. No paired vote or business rejection follows from those timeouts.
* One tracing position had no live question. Six paired attempts retain the exact original guard refusal, two partial transports each and no chat. The remaining paired measurement reached blind and investigative sends. Four chat requests included two tool-result deliveries, then a timeout with no matched terminal. Do not infer model use, a proof, or even the absence of a specific source from delivery counts alone.

Across 24 inputs, 23 singles completed and nine first pairs completed. Of those nine, one investigation timed out. Fourteen paired transports failed before chat. No terminal or model write earned credit. There is no measured improvement in the application readbacks. The [original comparison](BLIND_EVIDENCE.md) remains incomplete and its truth locked. Correctness, false adoptions, avoidable abstentions and genuine unknowns for this population remain unscored. None of these counts changes the historical public timeout pair or the separate six-position study.

### Financial consistency of those readbacks

[Strict failure and protocol](INCIDENT_LEDGER.md) · [Independent follow-up](POSTING_DIAGNOSIS.md) · [Aggregate](posting_diagnosis.json).

The first strict ledger audit failed on reconstruction of a physical payment row. There is no successful v1 report. The separate diagnostic applied the original check to all 72 financial observations and compared literal source cells separately. Each arm produced the same counts on the same inputs.

* Import covered 34 posted movements from four actions and four unresolved columns. Both the exact unit totals and physical before and after changes were checked.
* Payment kept both original strict denials per arm. Two physical rows carried declarations that differed from the constructor's reconstruction. Both affected groups were withheld. No decision was credited from a mismatched declaration. Of 36 physical observations, four were folded and 32 retained. Sixteen survived the first withdrawal. All amounts reconciled to explicit units in this cohort. This finding cannot resolve the four earlier currency discrepancies in [the separate regression](UNIT_SCOPE.md).
* Tracing covered 40 postings, including 24 later debits. Four windows remained unresolved. In the other four, independent checks covered 12 targets and 28 nonempty subsets. Three windows had prior funds. Eight subset bounds were unique and 20 ambiguous. In three subsets, an exact gross match did not force that level of exposure.

The per-position strict pass counts are 8, 6 and 8 of eight in the respective domains per arm. Retain the two template refusals per arm. The supplementary accounting check cannot identify a correct decision from the closed reference, add an adoption, or claim zero incorrect adoptions.

## Six separate native controls · interrupted registered study

[Design](ACCEPTANCE.md) · [original exit](native_stop.json) · [scoped recovery](NATIVE_RECOVERY.md) · [complete recovery chain](native_stage_sixth.json) · [transport method](NATIVE_TRANSPORT.md) · [binding](native_incident_bindings.json) · [counts](native_incident_transport.json).

**The original registered study did not pass.** Its measure stage exited 1 after two complete positions. The original guard in `measure._two` fired on the third paired decision. A passed review gate or assessed proof can trigger it. The unrecorded value remains unknown. The partial clock shows two distinct first workers, eight chat sends, six tool endings and one missing worker stop. That is insufficient to verify a terminal, proof or delivered tool history. The workspace and a byte-checked snapshot remain frozen. A separate disposable restoration verified cold state, three publication rollbacks, two preview-only cases and two real source withdrawals. Each untouched position then ran once in its own cold store. No repetition, replacement, score or timing comparison across processes.

The binding was independently verified at `9daaa4ca58d6054dc03c5412b88661ed2ff1180c` before the following label-free counts. The unchanged original publisher still refuses the stage. The rules application used a distinct store with no model input.

| Domain | Positions | Rule application actions | Withheld | Eligible native questions | Saved singles | Saved pairs | Verified terminal votes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Import | 2 | 1 | 1 | 2 | 2 | 1 | 0 |
| Same payment | 2 | 1 | 1 | 2 | 2 | 2 | 0 |
| Tracing | 2 | 1 | 1 | 0 | 0 | 0 | 0 |

The import pair with a receipt agreed above gate. The interrupted import pair remains in the denominator. Tracing had one rule already present and one unavailable question. Neither generated a request. Both payment pairs agreed below gate and proceeded through independent blind review. The business actions passed physical-source, readback, cold repeat, stale and rollback checks. Seven sources were retired and six financial states reopened empty. **Zero model write credit.** No unblinding. Correctness against the author ledger, avoidable abstentions, verified DSH corrections and incremental autonomy remain unscored.

## Payment review deadlines on the six controls

These are separate from the two public development timeouts and the eight original comparison failures before chat. See [deadline evidence](issuer_deadline.json), [limits](NATIVE_LIMITS.md) and [strict comparison](native_limit_checks.json). Use `python -B -m research.cloud_2p1.phase2.know_v1.issuer_deadline` to verify against the retained receipts. No retry or runtime change.

| Review request | Total HTTP time across the two investigations in seconds | Complete timely replies under the actual grant |
| --- | ---: | ---: |
| Blind | 318.730 | 2 |
| First investigative request | 1478.186 | 2 |
| Following the first tool | 742.095 | 2 |
| Following the second tool | 789.575 | 0 |

Both requests to each pair of first judges matched exactly. Three role identities per paired attempt were independently bound. The first investigative tool was schema in both cases. One second tool was a query, the other a summary. The summary is the only permitted value of `tool_2_other` in the supplemental reader. All four result digests matched and were forwarded, with no repeated argument or result inside either attempt. Neither attempt recorded an original row, citation or delivered knowledge text. Knowledge was offered twice. The four tools used 7.732 seconds in total. No elapsed-time inference demonstrates the model used a result.

Both final sends were tool-free, below the combined reserve. Both hosts recorded explicit timeout flags with absent exit codes. Neither produced a verified terminal. The combined decision duration including timeout handling was 3605.460 seconds. All six investigative grants exceeded the separate written durations and all six responses reached or exceeded those durations. Preserve both `native_http_timeout` results and withhold acceptance. No scope, placement or inference authority follows.

The [published runtime decision](runtime_decision.json) binds peer `f1e13934d72eae13b83617d538afa0f7cc1d0fa7`. The report still has SHA256 `f64d529729f47d6d83519818b6cf0666f719d26a0b7cec98cf0301a38eb77397` at `a5d63090eb386d0d200c2c5dca77a1b52eea9815`. Keep the existing registered default. No new controller comparison qualifies. The public [direction hint checks](HINT_SCOPE.md) and [readback](hint_scope.json) establish limits of the physical shape veto independently of any model response.

## Consolidated Linux decision and final independent checks

See [the decision by domain](DECISION.md), [public Git verification](public_review.py) and [integration gates](INTEGRATION.md). Keep the full population at 127 with 33 additional rule completions and 74 unresolved. Do not add the independent transfer, reconstructed comparisons or later boundary studies to that denominator. The unknown-unit exposure and original study failures remain acceptance blockers. No additional application writes were observed from the single or paired model arms.

The [original opening interruption](OPENING_INCIDENT.md) remains unscored. Its ungraded ledger history covers 186 movements. The [distinct simultaneous-conflict study](DUAL_BOOKS.md) used the original application thresholds and explicit ledger readings for both currencies. Both publishing stages were exercised on public books before enrollment. The independent plan was verified at `b2a84682bc8680a8b18cd7f4dfc1d208568f99be`, the complete observations at `0017a0b2513c0746a250fd8050739835fb52d0c1` and the aggregate at `d065ac1e8c9d4e86d9d9bdd2af6da4cf7dbca2ae`. The recheck reproduced SHA-256 `8897f1e110ee58dfd0380be97061bd608f26ed3e4c75e4a590c4e440b78ed375`. The prior guard completed two of twelve. The supplement added four, with all six supported decisions correct, six required holds, 132 exact postings and twelve final empty cases. Gross movements were CNY 21,362.29 and USD 21,418.41. Separate synthetic evidence only.

The public runtime report remains at `a5d63090eb386d0d200c2c5dca77a1b52eea9815` with SHA-256 `f64d529729f47d6d83519818b6cf0666f719d26a0b7cec98cf0301a38eb77397`. The earlier binary mismatch and independent canonical reproduction remain distinct from actual execution. The pinned peer report supplies no qualifying new treatment. Keep production defaults and every original score unchanged.
