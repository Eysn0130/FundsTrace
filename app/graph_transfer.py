"""Versioned canvas reads. Never cache money, names or an authoritative graph."""
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock
from uuid import uuid4
from weakref import ref

from fastapi import HTTPException
from pydantic_core import to_json

from . import analysis_snapshot, db, evidence_resolution
from .services import canvas_membership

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


def held_questions(case_id, revision):
    """Inspect the existing case proof without starting a file read that may retire a grant."""
    from . import confirmed_totals
    held = confirmed_totals._HELD.get((str(db.DB_PATH), int(case_id)))
    return held[1] if held and held[0] == revision else None


@dataclass(frozen=True)
class Support:
    """The case-wide reading used for the node splits, including witnesses absent at that reading."""
    database: Path
    state: str
    stamps: dict
    # A cold reading can fail to verify a file even when stat succeeds. Never join
    # its new split to old rows by stamp alone. Do not keep the case's questions alive.
    questions: ref | None

    @classmethod
    def of(cls, reading):
        questions = reading.questions if reading.state == "settled" else None
        stamps = dict(questions.carrier_stamps) if questions is not None else {}
        return cls(db.DB_PATH, reading.state, stamps, ref(questions) if stamps else None)

    def current(self):
        from .services import upgrade_reread
        return self.database == db.DB_PATH and (not self.stamps or upgrade_reread.support_is_current(self.stamps))


class Canvas(dict):
    """A detached answer. The live membership watch and original evidence stay off the wire."""

    def __init__(self, graph, drawing, support, *, kept=False):
        super().__init__(graph)
        self.drawing, self.support = drawing, support
        self.kept = kept
        self.index = None

    def pending(self):
        # Keep counted amounts. G6 reads an explicit split ahead of the drawing's unread mark.
        self.index = self.support = None
        self.pop("_frame", None)
        self["ledgers_unread"] = self.get("ledgers_unread") or "pending"
        for node in self["nodes"]:
            node.pop("in_certainty", None)
            node.pop("out_certainty", None)
            node.pop("questions_elsewhere", None)

    def bound(self):
        return self.drawing is None or (self.drawing.database == db.DB_PATH
                                        and self.drawing.digest == self["membership_digest"]
                                        and not self.drawing.retired.is_set())

    def supported(self):
        if self.support is None:
            return True  # Already pending, with the splits removed.
        if not self.support.current() or (self.support.state == "settled" and self.get("ledgers_unread")):
            return False
        if self.drawing is not None and self.support.questions is not None:
            # A cold verification can supersede a kept proof even at the same stamp.
            # A fresh projection need not have been retained to stand on its own.
            known = held_questions(self.drawing.case, self["analysis_revision"])
            return not self.kept if known is None else known is self.support.questions()
        return True

    def check(self, *, partial=False):
        supported = self.supported()
        if not self.bound():
            raise HTTPException(409, "本次图谱读取已失效，请重新读取画布")
        if supported:
            return
        if partial or self.get("_frame", {}).get("base"):
            # An index can name a previously settled row. It cannot be made pending here.
            raise HTTPException(409, "原件的支持证据已变化，请重试。")
        self.pending()

    def publish(self):
        if self.index is not None:
            _remember(self["_frame"]["id"], self.index)


@dataclass(frozen=True)
class Frame:
    scope: tuple
    nodes: bytes
    edges: bytes
    members: array | None
    decorations: bytes | None
    support: Support | None
    drawing: canvas_membership.Drawing | None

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


def changes(case_id, canvas_id, token, *, support=None):
    """Resolve the membership frontier, or decline reuse before projection."""
    with _lock:
        old = _frames.get(token)
    if not old or old.members is None or old.drawing is None or old.scope[:2] != (case_id, canvas_id):
        return None
    if old.support is None or old.support != support or not old.support.current():
        return None
    if old.scope[2] != analysis_snapshot.revision(case_id):
        return None
    resolution = evidence_resolution.summary(case_id)
    if old.scope[3] != (resolution or {}).get("revision") or old.decorations != _decorations(case_id):
        return None
    tracked = [row["flow_id"] for row in db.q_raw(
        "select flow_id from tracked_flows where case_id=? and canvas_id=?", [case_id, canvas_id])]
    changed = sorted(set(old.members).symmetric_difference(tracked))
    # A membership edit may use the frontier below. Returning to the old set
    # after two commits is a new drawing, even if its digest is identical.
    if not changed and old.drawing.retired.is_set():
        return None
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
            and not exists (select 1 from covered_payments c where c.case_id=f.case_id and c.flow_id=f.id)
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


def _remember(token, index):
    with _lock:
        _frames[token] = index
        while len(_frames) > 6 or sum(v.size for v in _frames.values()) > _MAX_ROWS:
            _frames.popitem(last=False)


def encode(graph, case_id, canvas_id, token, *, delta=None, dependencies=False):
    """An ordinary read can always replace an evicted or ineligible frame."""
    if delta is None and (len(graph["nodes"]) < _MIN_NODES or len(graph["nodes"]) + len(graph["edges"]) > _MAX_ROWS):
        return graph
    scope = (case_id, canvas_id, graph["analysis_revision"], graph["resolution_revision"])
    support, drawing = (graph.support, graph.drawing) if isinstance(graph, Canvas) else (None, None)
    with _lock:
        prior = delta.prior if delta else _frames.get(token)
    if prior is not None and (prior.scope != scope or prior.support != support or
                              (not delta and prior.drawing is not None and prior.drawing.retired.is_set()
                               and prior.drawing.digest == graph.get("membership_digest"))):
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
    # An already serialized graph has no proof of which originals its projection
    # used. Its row hashes can still compress a full read, never skip calculation.
    if dependencies and support is not None and drawing is not None and len(graph["tracked_ids"]) <= _MAX_ROWS:
        if delta or (len(edge_rows) > 1
                     and not db.q_raw("select 1 from source_ledger_index where case_id=? limit 1", [case_id])
                     and not any(n.get("name_leaf") for n in graph["nodes"])
                     and not any(e.get("kind") == "source_ledger" or e.get("source_observation_notice")
                                 for e in graph["edges"])
                     and sum(len(e["ids"]) for e in graph["edges"]) == len(graph["tracked_ids"])):
            members = array("q", graph["tracked_ids"])
            decorations = prior.decorations if delta else _decorations(case_id)
    frame = uuid4().hex
    index = Frame(scope, nodes, edges, members, decorations, support, drawing)
    result = {**graph, "nodes": node_rows, "edges": edge_rows,
              "_frame": {"id": frame, "base": token if prior else None,
                         "case_id": case_id, "canvas_id": canvas_id,
                         "node_count": len(node_rows), "edge_count": len(edge_rows)}}
    if isinstance(graph, Canvas):
        # Stage the index until the response is complete. An abandoned or stale
        # read must not evict the frame the client still owns.
        result = Canvas(result, drawing, support, kept=graph.kept)
        result.index = index
    else:
        _remember(frame, index)
    return result


def stream_rows(graph):
    """Serialize a completed, detached projection. No database access during delivery."""
    if isinstance(graph, Canvas) and not (graph.supported() and graph.bound()):
        return
    nodes, edges = graph["nodes"], graph["edges"]
    facts = {k: v for k, v in graph.items() if k not in ("nodes", "edges")}
    yield to_json(("graph-v1", len(nodes), len(edges), facts)) + b"\n"
    for name, rows in (("nodes", nodes), ("edges", edges)):
        for start in range(0, len(rows), _BATCH_SIZE):
            yield to_json((name, start, rows[start:start + _BATCH_SIZE])) + b"\n"
    # The client publishes only complete streams. A long transfer may outlive its proof.
    if isinstance(graph, Canvas):
        if not (graph.supported() and graph.bound()):
            return
        graph.publish()
    yield b'["complete"]\n'
