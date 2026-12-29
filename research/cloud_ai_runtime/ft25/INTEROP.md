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
