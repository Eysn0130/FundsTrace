"""Versioned canvas reads. Never cache money, names or an authoritative graph."""
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from threading import Lock
from uuid import uuid4

from pydantic_core import to_json

from . import analysis_snapshot, db, evidence_resolution, source_ledger

STREAM_TYPE = "application/x-ndjson"
_BATCH_SIZE = 2048
_MIN_NODES = 8000
# Store one identity digest and one content digest per row, in wire order.
# A 500k-account tree plus an append must fit in one frame (70.4 MB
# of digests across the cache). Evict older versions by total row count.
_DIGEST = sha256().digest_size
_STRIDE = 2 * _DIGEST
_MAX_ROWS = 1_100_000
_lock = Lock()
_frames = OrderedDict()


@dataclass(frozen=True)
class Frame:
    scope: tuple
    nodes: bytes
    edges: bytes
    members: array | None
    decorations: bytes | None

    @property
    def size(self):
        return (len(self.nodes) + len(self.edges)) // _STRIDE


@dataclass(frozen=True)
class Changes:
    prior: Frame
    tracked: list
    accounts: set
    pairs: set


def _key(value):
    return sha256(to_json(value)).digest()


def _decorations(case_id):
    # User edits to roles, IDs and photos need not invalidate the analysis
    # generation. Include those inputs in the same committed read snapshot.
    return _key([db.q_raw(f"select {columns} from {table} where case_id=? order by all", [case_id])
                 for table, columns in (("effective_main_accounts", "account,name"),
                                        ("effective_account_ids", "account,id_no"),
                                        ("effective_account_photos", "account,updated_at"))])


def changes(case_id, canvas_id, token):
    """Resolve the membership frontier, or decline reuse before projection."""
    with _lock:
        old = _frames.get(token)
    if not old or old.members is None or old.scope[:2] != (case_id, canvas_id):
        return None
    if old.scope[2] != analysis_snapshot.revision(case_id):
        return None
    resolution = evidence_resolution.summary(case_id)
    if old.scope[3] != (resolution or {}).get("revision") or old.decorations != _decorations(case_id):
        return None
    tracked = [row["flow_id"] for row in db.q_raw(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])]
    changed = sorted(set(old.members).symmetric_difference(tracked))
    if len(changed) > len(old.nodes) // _STRIDE // 3 or len(tracked) > _MAX_ROWS:
        return None
    accounts, pairs = set(), set()
    if changed:
        # A member participating in a fold, a confirmed event, or a shared
        # time-basis decision can change the representative on another edge.
        # Such edits require full evaluation, as do one-sided/ledger records.
        rows = db.q_raw("""
            with changed as (select unnest(?::bigint[]) id)
            select f.id,f.payer_account a,f.payee_account b,f.self_account own
            from effective_flows f join changed using(id)
            where f.case_id=? and coalesce(f.payer_account,'')<>'' and coalesce(f.payee_account,'')<>''
            and not exists (select 1 from event_members m where m.case_id=f.case_id and m.flow_id=f.id
                            and (m.status='confirmed' or m.reason='time_basis_incomparable'))
            and not exists (select 1 from same_side_folds s where s.case_id=f.case_id and s.flow_id=f.id)
            and not exists (select 1 from mirror_pairs p where p.case_id=f.case_id and p.flow_id=f.id)
            and not exists (select 1 from source_ledger_index l where l.case_id=f.case_id and l.flow_id=f.id)
            """, [changed, case_id])
        if len(rows) != len(changed):
            return None
        for row in rows:
            accounts.update((row["a"], row["b"]))
            if row["own"]:
                accounts.add(row["own"])
            pairs.add((row["a"], row["b"]))
        # Independently scoped card aliases can refer to a third account.
        accounts.update(row["account"] for row in db.q_raw(
            "select distinct account from flow_source_card_aliases where case_id=? "
            "and flow_id in (select unnest(?::bigint[])) and account<>''", [case_id, changed]))
    if (len(old.edges) // _STRIDE - len(pairs) <= 1 or len(old.nodes) // _STRIDE - len(accounts) < _MIN_NODES
            or old.size + len(accounts) + len(pairs) > _MAX_ROWS):
        return None
    return Changes(old, tracked, accounts, pairs)


def _index(rows, previous, identity, changed):
    index, encoded = bytearray(), []
    dirty = None if changed is None else {_key(value) for value in changed}
    # Only the affected identities need an offset table on a membership
    # read. Copy whole unchanged runs, preserving the prior wire offsets.
    offsets = {}
    start = 0
    for pos in range(0, len(previous), _STRIDE):
        key = previous[pos:pos + _DIGEST]
        if dirty is not None:
            if key not in dirty:
                continue
            if pos > start:
                index.extend(previous[start:pos])
                encoded.extend(range(start // _STRIDE, pos // _STRIDE))
            start = pos + _STRIDE
        offsets[key] = pos
    if dirty is not None and start < len(previous):
        index.extend(previous[start:])
        encoded.extend(range(start // _STRIDE, len(previous) // _STRIDE))
    seen = set()
    for row in rows:
        key = _key(identity(row))
        if key in seen or (dirty is not None and key not in dirty):
            return None, None
        seen.add(key)
        digest = _key(row)
        pos = offsets.get(key)
        index.extend(key)
        index.extend(digest)
        same = pos is not None and previous[pos + _DIGEST:pos + _STRIDE] == digest
        encoded.append(pos // _STRIDE if same else row)
    return bytes(index), encoded


def encode(graph, case_id, canvas_id, token, *, delta=None, dependencies=False):
    """An ordinary read can always replace an evicted or ineligible frame."""
    if delta is None and (len(graph["nodes"]) < _MIN_NODES or len(graph["nodes"]) + len(graph["edges"]) > _MAX_ROWS):
        return graph
    scope = (case_id, canvas_id, graph["analysis_revision"], graph["resolution_revision"])
    with _lock:
        prior = delta.prior if delta else _frames.get(token)
    if prior is not None and prior.scope != scope:
        if delta:
            raise ValueError("inconsistent graph read snapshot")
        prior = None
    nodes, node_rows = _index(graph["nodes"], prior.nodes if prior else b'',
                              lambda n: n["account"], delta.accounts if delta else None)
    edges, edge_rows = _index(graph["edges"], prior.edges if prior else b'',
                              lambda e: (e.get("source"), e.get("target")), delta.pairs if delta else None)
    if nodes is None or edges is None:
        if delta:
            raise ValueError("duplicate graph identity")
        return graph
    members = decorations = None
    if dependencies and len(graph["tracked_ids"]) <= _MAX_ROWS:
        if delta or (len(edge_rows) > 1
                     and not db.q_raw("select 1 from source_ledger_index where case_id=? limit 1", [case_id])
                     # Tracking the last row of a member can expose other pairs.
                     and not source_ledger.has_inverted_questions(case_id)
                     and not any(n.get("name_leaf") for n in graph["nodes"])
                     and not any(e.get("kind") == "source_ledger" or e.get("source_observation_notice")
                                 for e in graph["edges"])
                     and sum(len(e["ids"]) for e in graph["edges"]) == len(graph["tracked_ids"])):
            members = array("q", graph["tracked_ids"])
            decorations = prior.decorations if delta else _decorations(case_id)
    frame = uuid4().hex
    with _lock:
        _frames[frame] = Frame(scope, nodes, edges, members, decorations)
        while len(_frames) > 6 or sum(v.size for v in _frames.values()) > _MAX_ROWS:
            _frames.popitem(last=False)
    return {**graph, "nodes": node_rows, "edges": edge_rows,
            "_frame": {"id": frame, "base": token if prior else None,
                       "case_id": case_id, "canvas_id": canvas_id,
                       "node_count": len(node_rows), "edge_count": len(edge_rows)}}


def stream_rows(graph):
    """Serialize a completed, detached projection. No database access during delivery."""
    nodes, edges = graph["nodes"], graph["edges"]
    facts = {k: v for k, v in graph.items() if k not in ("nodes", "edges")}
    yield to_json(("graph-v1", len(nodes), len(edges), facts)) + b"\n"
    for name, rows in (("nodes", nodes), ("edges", edges)):
        for start in range(0, len(rows), _BATCH_SIZE):
            yield to_json((name, start, rows[start:start + _BATCH_SIZE])) + b"\n"
    yield b'["complete"]\n'
