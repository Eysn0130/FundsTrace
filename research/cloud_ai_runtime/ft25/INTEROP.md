# FT25 runtime crosswalk v1

Read the semantic owner's public [DSH_REPLAY.md](https://github.com/Eysn0130/FundsTrace/blob/d2ce1d026b3ca3501c253ade19b7f60d1d623866/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md)
first. This snapshot describes transport and a peer build. A canonical
semantic interface and vector set are still pending here. No semantic
version, capability, applicability or adoption is inferred from this table.
Existing replay readers continue to read the original files unchanged.

| Observation | Existing names and producer | Limit of the observation |
| --- | --- | --- |
| Request | [Binding](engine/src/authority.rs) and [Request](engine/src/review.rs) with purpose, scope, permission, source, runtime, worker, turn, body and limit | Compare exact request bytes by SHA-256. A model proposal cannot grant authority. |
| Deadline | open.end and send.limit in [bridge](bridge_v2.py), overall_left_s in [readback](readback_v1.py) | One monotonic budget includes retries. The first and blind limits remain tighter. Cancellation or expiry precludes delivery. |
| Evidence | review.tools with name, arguments_sha256, call_id_sha256 and result_sha256, then posts and [audit](proof_v2.py) | Execution, acceptance and delivery on the next request need independent checks. Preserve every reference. |
| Response | posts.response, review.terminal_match, eligible, outcome.complete_investigation and gate_passed in [summary](summary.py) | Transport, terminal parsing, verification and actual adoption are separate. No score means unknown. |
| Revocation | bind, revoke and authority in [controller](engine/src/authority.rs), lookup ticket in [vectors](engine/src/vectors.rs) | Check at lookup and use. Rebind, withdrawal, cancellation and cold reopen cannot restore an old ticket. |
| Worker and build | release, executable, role, birth, parent and socket checked by [proof](proof_v2.py), [build inventory](rebuild.py) | An equal source digest alone cannot identify a binary. Keep local process details private. |

Only synthetic correlation identifiers may cross the reporting boundary.
Cache keys bind session, case, epoch (issuance), grant, permission, source,
edition, revision, purpose, role, model and runtime. Recheck original bytes
and authorization on reuse. The cache cannot store a verdict. Preserve
amounts, currency, units, precision, observation identities, ambiguity and
references exactly as supplied by the semantic contract. No float coercion,
missing defaults, label assignment, promotion or writes. Unsupported versions,
constraints or scope must fail explicitly. A new reader requires independent
positive, near-miss and mid-use withdrawal checks before interoperability
can be claimed.

See [retrieval](KNOWLEDGE.md), [replay and build](../DSH_RUNTIME.md) and
the [unchanged comparison plan](PLAN.md).

## Compatibility record · FT-AUDIT-5-1229

This entry supersedes the opening snapshot's pending status. Preserve that
historical note and all producer files. The canonical
[SEMANTICS.md](https://github.com/Eysn0130/FundsTrace/blob/2ddc9b69273a8044fef76da60eebcf12917d9c4b/research/cloud_2p1/phase2/know_v1/SEMANTICS.md)
is available. Its SHA-256 is
`1c943627a3d5b0b2245c2e944a20a059f2b95af41380a75bf7742210d91cb859`.
Use the owner's [v1 clarification](https://github.com/Eysn0130/FundsTrace/blob/3fb191d582963db176d321632a72c52b96eb6954/research/cloud_2p1/phase2/know_v1/COMPATIBILITY.md)
and [attempt controls](https://github.com/Eysn0130/FundsTrace/blob/3fb191d582963db176d321632a72c52b96eb6954/research/cloud_2p1/phase2/know_v1/attempt_vectors.json).
The optional join is `ft25-attempt/1`. Keep `ft25-semantic/1`,
`synthetic-interchange-rule/1` and `settled-transfer.1` as agreed.

| Public input | Exact version | Fields kept apart |
| --- | --- | --- |
| [Business observations](https://github.com/Eysn0130/FundsTrace/blob/2ddc9b69273a8044fef76da60eebcf12917d9c4b/research/cloud_2p1/phase2/know_v1/reference_readback.json) | `2ddc9b69273a8044fef76da60eebcf12917d9c4b` | `observations[order].cases` retains business `correlation_id` and `verified=false` |
| [Runtime observations](../evidence/ft25_delivery_reference.json) | `b43dd0763fad026d248b213981d9e233587ad112` | `observations` retains runtime `correlation_id` and `verified=null` |
| [AB](../evidence/ft25_reference_ab.json) and [BA](../evidence/ft25_reference_ba.json) | `9e08472a3ef4fde3678d97d568b40ffef2abcd27` | Use the paired `two` arm, original `order`, exact archive, source, presentation, input and ordered evidence |
| [Partial window reply](../evidence/ft25_pinned_ab_cut.json) | `bf671882bfe05ed536364ad8b1a8793dc293a8b9` | Separate pinned run. No business counterpart or reference alias |

The business array can be stored in another order. The experiment cannot.
AB ran window then issuer. BA ran issuer then window. All four request and
tool-chain digests match by attempt. All four local ID pairs differ. The
business reader used the public revision, order and kind. The runtime
reader used name, observation revision and kind. Keep each label opaque.
Pair identities only after checking every delivery, next POST and exact
binding. Never derive a missing alias. Each side retains its own
`proposed`, `delivered`, `verified`, `adopted`, `answer`, `score`,
`stage`, `terminal_match`, `gate_passed` and `reason`. Keep recorded
adoptions at zero and measured financial write null. No observation
grants a new permission. The [bounded reader tests](test_framing_boundary.py)
cover ingress, cancellation and the original deadline independently.

## Public attempt readback

The [compact receipt](../evidence/ft25_interop_alias.json) and
[reader](alias_readback.py) use the owner's `ft25-attempt/1`.
Each of the four observation objects matches the owner’s independent
[readback](https://github.com/Eysn0130/FundsTrace/blob/5e340615b0d8a7862d142f1cab2000f64ae70d12/research/cloud_2p1/phase2/know_v1/attempt_checks.json)
field for field. Proof status comes only from that publication. It is
unknown for both issuer attempts and window AB. Window BA has an
explicit failed proof. All 26 deliveries are included, including their
turns, call, argument, result and following request digests. The
`unmatched` diagnostic is the separate bounded reply. Its seven
deliveries have seven distinct results. Repeating an argument does
not establish a repeated result. Its observed prefix has no full
response digest and cannot acquire a business alias.

Use a full history of this dedicated checkout and run from its root.
Set `V` to a new private scratch directory and `TRANSPORT` to the
[public baseline](../DSH_RUNTIME.md#recheck-the-public-baseline) transport.
The reader verifies the whole files before decoding and checks local
historical archives against their publication revisions. No peer code
is executed.

```sh
set -eC
P=research/cloud_ai_runtime
base=repos/Eysn0130/FundsTrace/contents/research/cloud_2p1/phase2/know_v1
for f in SEMANTICS.md reference_readback.json COMPATIBILITY.md attempt_vectors.json attempt_checks.json
do
  case "$f" in
    SEMANTICS.md|reference_readback.json) r=2ddc9b69273a8044fef76da60eebcf12917d9c4b ;;
    COMPATIBILITY.md|attempt_vectors.json) r=3fb191d582963db176d321632a72c52b96eb6954 ;;
    attempt_checks.json) r=5e340615b0d8a7862d142f1cab2000f64ae70d12 ;;
  esac
  gh api -H 'Accept: application/vnd.github.raw+json' "$base/$f?ref=$r" > "$V/$f"
done
python3 -B "$P/ft25/alias_readback.py" "$V" "$TRANSPORT" |
  cmp - "$P/evidence/ft25_interop_alias.json"
python3 -B "$P/ft25/alias_checks.py" "$V" "$TRANSPORT"
```

[Controls](alias_checks.py) independently exercised the 24 golden join
events, 29 further denials and six changes during use. The comparison
accepts one snapshot per caller-held read lock, rechecks it on use,
rejects recursive publication and preserves the first refusal. The
local test scope and clocks exercise read permission only. They cannot
issue or reactivate an application grant. Replay the file comparison
in a fresh invocation. Leave historical observations unchanged.

## Optional Rust retrieval boundary

The [library](interop/src/lib.rs) checks one synthetic knowledge handoff
against the owner's pinned [contract](https://github.com/Eysn0130/FundsTrace/blob/28e2b28148339d70232860e573f3d1ae88afb02c/research/cloud_2p1/phase2/know_v1/SEMANTICS.md).
The [profile reader](interop/src/profile.rs) takes required capabilities
from its common list and three domain rows. Use the same schema, evidence
revision and operator as in the compatibility record above. Require explicit
synthetic-only use, both offers and a unique correlation label. An extra
offered capability cannot expand the request. Bind the three exact byte
digests as well as the canonical header. Keep this record outside the model
and tool requests.

The original host is responsible for grant issuance, live worker attestation
and deciding whether evidence is valid. Supply a trusted `Grant` and `Live`
snapshot after those checks. No serialized caller grant is accepted.
Use one `Boundary` per owner and hold the issuer lock through delivery.

1. Call `start` with the profile, both offers, live bytes and original
   absolute budget. This closes the previous reference even on failed
   rebind. A retry before lookup replaces the ticket without extending
   the deadline. The first, blind, lookup and overall limits still apply.
   A timing check for a model phase cannot open a knowledge handoff.
2. Call `lookup`, then `readback` with an independent issuer digest.
   Recheck grant, identity, original, request, monotonic clock and approval
   time on every transition. The original packet and the runtime's source
   registration are different inputs. Preserve both. Money, precision,
   units, IDs, ambiguity and references travel as supplied. The
   [lossless reader](interop/src/strict.rs) rejects repeated keys, floats,
   negative zero and out-of-range metadata in the side record. It leaves
   native model probability parsing unchanged.
3. Call `release` once under that same lock. Check exact evidence bytes
   again. Refusals stick. Cancel the current ticket or withdraw the whole
   binding, including a replacement retry. Use `reopen` after an unobserved
   gap. A stale callback cannot close a replacement generation.
4. Save `checkpoint` under issuer control before exposing the ticket.
   It contains only spent label hashes and session epoch high-water marks.
   `after_restart` needs the latest bytes and a separately retained,
   trusted digest. The host must prevent rollback of both. It restores no
   ticket or evidence. Refuse missing history or a full 4096-attempt
   owner. Never fall back to empty history on reopen. The test host
   simulates persistence. It does not implement a desktop grant store.

The boundary compares bytes and timing. It cannot award a proof, change
a withheld reason, promote knowledge or authorize a write. Preserve actual
worker identity through the existing [proof](proof_v2.py) and
[controller build record](../DSH_RUNTIME.md#controller-build-identity-for-independent-verification).
The tests here use synthetic worker and clock inputs. No measured binary
or prior producer is rebuilt by these checks.

### Independent public controls

Use the owner's [semantic vectors](https://github.com/Eysn0130/FundsTrace/blob/28e2b28148339d70232860e573f3d1ae88afb02c/research/cloud_2p1/phase2/know_v1/semantic_vectors.json)
and the compatibility vectors linked above. Use a fresh private directory
`V` and an empty `CARGO_TARGET_DIR` outside the checkout, separate from
the controllers. Set `P=research/cloud_ai_runtime` from this checkout's
root. Use the same Linux x86-64 Rust 1.91.1 environment as M27. The
[lockfile](interop/Cargo.lock) adds one local package to the engine lock.

| Public object | Bytes | Git blob | SHA-256 |
| --- | ---: | --- | --- |
| SEMANTICS.md | 11716 | `6c77b0ede0331ab664dca81093700677d4ad50a8` | `1c943627a3d5b0b2245c2e944a20a059f2b95af41380a75bf7742210d91cb859` |
| semantic_vectors.json | 7357 | `151a96368f55955cd5ab5833fcb96eb449875e11` | `46248827e35775e2e543dbd12601dc91e907b3f13190e4c08a995d12ae01c8c6` |
| attempt_vectors.json | 1939 | `346fa267f4d3add17d7b9cce220086029fd85f54` | `31ae00d81aebd25a9fff473e80e64f36ed1f77031dd7d3f344f375d0a98cf109` |

```sh
set -eu
api=repos/Eysn0130/FundsTrace/contents/research/cloud_2p1/phase2/know_v1
for f in SEMANTICS.md semantic_vectors.json attempt_vectors.json
do
  ref=28e2b28148339d70232860e573f3d1ae88afb02c
  if [ "$f" = attempt_vectors.json ]; then ref=3fb191d582963db176d321632a72c52b96eb6954; fi
  gh api -H 'Accept: application/vnd.github.raw+json' "$api/$f?ref=$ref" > "$V/$f"
  git hash-object "$V/$f"
done
export CARGO_BUILD_JOBS=1
m="$P/ft25/interop/Cargo.toml"
cargo fmt --manifest-path "$m" --check
cargo test --release --locked --offline --manifest-path "$m"
cargo clippy --release --locked --offline --manifest-path "$m" --all-targets -- -D warnings
cargo build --release --locked --offline --manifest-path "$m"
b="$CARGO_TARGET_DIR/release"
python3 -B "$P/ft25/public_vectors.py" "$b/ft25-interop" "$V"
"$b/ft25-capabilities" "$V/SEMANTICS.md" "$V/attempt_vectors.json"
```

Two empty targets produced the same binaries and reports using the same
checkout, compiler and registry layout. Different paths may change ELF
identity. Compare observation digests separately from executable digests.

| Object | SHA-256 |
| --- | --- |
| Lock | `f015cb1b16f608be76da14eedeb2a3664b00fd9dffd0d2b84f554f39e0af84e7` |
| ft25-interop | `e785e9bba9ff589f89d625ff9549235b4f708a9bc1ab8a8f6d0984756bb18fb2` |
| CLI observation bytes | `08fda09847f4cca615accf9d6247481c25d5e01124a44e60d0a9a50932b94716` |
| Python readback including executable hash | `40e07901dce65f9915cb0bf6749882d41133845cde74e2a5f9e7a0f3fbfcfd0d` |
| ft25-capabilities | `b5e0a7e120bba1602aa24df131279f9652cc7e6610e24c3214d18a1901d3cee7` |
| Capability output | `63c9b575d546b7fe55d559944d2f56b62032ab7b031d02395e23965c8f418791` |

Both builds passed 15 Rust tests, formatting and Clippy. The
[Python reader](public_vectors.py) independently reconstructs packet
and document bytes with CSV parsing. All 18 cases matched, including
eight cell edits. Ten current results passed unchanged, three supported
and seven physical refusals. Eight runtime denials matched the producer's
distinct expectations. Each of 14 corrupted readbacks failed, including
four before the late adverse event. All 11 offer controls passed for each
of direction, issuer and window. Six additional one-sided offer gaps
failed closed. These tests transport opaque examples and inject events.
They do not score the owner's proof. Use the single public attempt
receipt above for real reference history and the rejected partial reply.

## Independent audit of the public attempt receipt

The semantic owner published the [independent comparison](https://github.com/Eysn0130/FundsTrace/blob/7821c4bc19193c7f4beb91ced63df52fb6e42b23/research/cloud_2p1/phase2/know_v1/alias_readback.json)
and [commands](https://github.com/Eysn0130/FundsTrace/blob/7821c4bc19193c7f4beb91ced63df52fb6e42b23/research/cloud_2p1/phase2/know_v1/DSH_REPLAY.md).
At runtime revision `593ed2b1009d2ccc1ba02519c80175523cc5c8f3`
the [single alias receipt](../evidence/ft25_interop_alias.json) still
had SHA-256 `5c68895fa797bc659a4736a881c5fe27b2963646e99015ba681c9fbadf926b83`.
The 697-byte peer check has SHA-256
`bbc530538ddf3e2a67caee2ec7983cee29cbf25418531ae4edc49c73aac43f24`.
It confirms all four joins, eight local aliases, 26 ordered deliveries,
four unknown runtime verification values, four unverified business results,
one failed proof and one unmatched partial. The peer rejected 212
mutations. Zero measured writes in this aggregate means there is no
measured write receipt. Preserve each individual unknown. The later
mixed runs have distinct archives and cannot inherit any reference ID.

## Single-use comparison · typed alias controls

The [public ID controls](https://github.com/Eysn0130/FundsTrace/blob/13d84805bd285594c657edebc9c60ba452b55e75/research/cloud_2p1/phase2/know_v1/alias_vectors.json)
extend the synthetic tests for the same `ft25-attempt/1` crosswalk.
Keep the pinned [semantic definition](https://github.com/Eysn0130/FundsTrace/blob/2ddc9b69273a8044fef76da60eebcf12917d9c4b/research/cloud_2p1/phase2/know_v1/SEMANTICS.md)
and the original five peer files above. Set `ALIAS` to an unused
file outside the checkout and retain the original transport.

```sh
set -eC
r=13d84805bd285594c657edebc9c60ba452b55e75
gh api -H 'Accept: application/vnd.github.raw+json' "$base/alias_vectors.json?ref=$r" > "$ALIAS"
test "$(git hash-object "$ALIAS")" = 20cb151d38fb288861f909aa38c174f6a45390f4
python3 -B "$P/ft25/alias_once.py" "$V" "$TRANSPORT" "$ALIAS" | sha256sum
```

The 492 bytes have SHA-256
`2d9d2ae9158dd390da1f581baaaa542b6c51c05d53447055c234e1096d58f7e5`.
The [additional boundary](alias_once.py) spends a read before calling
the original reader, takes a detached snapshot after the grant check
and compares the source again before return. Keep the caller's read
lock through handoff. Each new comparison needs its own current grant.
The original reader still preserves its first refusal. Only the new
outer operation reports `unsupported_scope` on reuse.

The Python output including newline hashes to
`416edc06f2dacfa163e993510bac83af2531d8149df2723aa5f4bec77706f32c`.
All four histories reproduced the single published receipt byte for
byte. Across eight ID positions the reader refused 80 present invalid
values with `unsupported_scope` and eight absent fields with
`missing_constraint`. Preserve the historical peer `malformed` code
for the 16 container examples. Three more tests covered pre-read
revocation, mutation during use and late withdrawal. Each of these
91 refusals and the valid comparison denied a second read. The 24,
29 and six original controls passed again. Runtime verification and
financial writes remain unknown. No application permission was issued.

[Typed header probe](typed_headers/src/main.rs) checks the same
examples at three independent offer positions against the unmodified
M42 library. Its predeclared counts are 33 denials per position and
three compatible offers. Build in a fresh target only after the serial
measurement has exited.

## Typed header results

Two new offline release targets at source revision
`68e90b19a557cbca8a54b96f2216dbcf17b79119` produced identical
binaries and observations using rustc 1.91.1 on Linux x86-64. Both
format and Clippy checks passed. All three compatible offers passed.
Each of the required header, sender and receiver positions refused
33 adverse offers. A successful negotiation conveys no authority.
Reproduce in two empty targets with the same normalized paths.

```sh
m="$P/ft25/typed_headers/Cargo.toml"
export CARGO_NET_OFFLINE=true CARGO_BUILD_JOBS=1
export RUSTFLAGS="--remap-path-prefix=$PWD=source --remap-path-prefix=$R=store"
cargo fmt --manifest-path "$m" -- --check
cargo build --locked --offline --release --manifest-path "$m"
cargo clippy --locked --offline --release --all-targets --manifest-path "$m" -- -D warnings
b="$CARGO_TARGET_DIR/release/ft25-typed-headers"
sha256sum "$m" "$P/ft25/typed_headers/Cargo.lock" "$b"
"$b" "$V/SEMANTICS.md" "$ALIAS" | sha256sum
```

| Artifact | SHA-256 |
| --- | --- |
| Lock | `bd49a15a5b38af4492939f73e00e73da3bdcd2e1fc9cfc730717bceac1ec9dd0` |
| Executable | `1566847ebb6fb806a07c5d68fe6b91907e66d14accfc9afa9e87e25041f05a11` |
| Output with newline | `53169611a6cef4163e6dcf472ff7050d520f08e8029d9c2308fd56ba6b3317ed` |
