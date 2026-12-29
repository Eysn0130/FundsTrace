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
