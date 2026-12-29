"""A versioned explicit-before direction proof, installed only in the private root.

Default balance-chain thresholds and model eligibility remain untouched. The application
still stages, reads, vetoes, re-proves and freezes its own column decision.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
import json

from app import analysis_snapshot, db
from app.services import imports, import_column_decision as decisions
from app.services.decisions import import_queue as queue, import_agreement
from .. import mapping
from .composition import controlled
from .engine import Original, evaluate, require

POLICY = "explicit_before_by_ledger_v1"
_ACTIVE = ContextVar("cloud2p1_column", default=None)


@dataclass(frozen=True)
class Offer:
    case: int
    upload: str
    analysis: str
    revision: str
    source: str
    view: str
    member: str
    last: int
    fields: tuple
    proof: str

    def scope(self):
        return dict(source_sha256=self.source, member_path=self.member, header_row=1,
                    region_last_row=self.last, preview_revision=self.revision, region_fields=self.fields)


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _proof(case, upload, scope, region):
    if not region or region.outside or dict(region.decided) != mapping.ROLES:
        return
    session = imports._session(case, upload)
    data = json.loads(session["request_json"] or "{}")
    if (session["sha256"] != scope["source_sha256"] or session["suffix"] != ".csv"
            or session["size_bytes"] > 2**21 or session["mode"] != "B" or decisions.frozen(data)
            or data.get("_table_overrides") or decisions.frozen_readings(data)):
        return
    with imports._source(session, snapshot=True) as stream:
        original = Original(stream.read(), session["sha256"])
    result = evaluate("direction", [original])
    if result["status"] != "supported":
        return
    rust = result["proof"]
    if (set(region.headings) != set(range(1, 8)) or set(region.cells) != set(region.headings)
            or region.rows != tuple(range(2, rust["rows"] + 2)) or region.rows[-1] != scope["region_last_row"]
            or queue._direction_refusal(region, 3, require_pair=True)
            or import_agreement.withdrawn(queue._header_digest(region.headings), "direction", 3)):
        return
    # No display normalization, second table or dropped physical row can stand in for a posting.
    physical = [list(region.headings[i] for i in range(1, 8))]
    physical.extend(map(list, zip(*(region.cells[i] for i in range(1, 8)), strict=True)))
    if physical != [line.split(",") for line in original.data.decode().splitlines()]:
        return
    binding = dict(import_id=upload, source_sha256=session["sha256"], member_path=scope["member_path"],
                   header_row=1, region_last_row=scope["region_last_row"], revision=scope["preview_revision"],
                   readings=data.get(imports.READINGS_KEY) or {})
    witness = mapping.bound(case, binding)
    if witness["choice"] != "direction" or witness["rows"] != list(region.rows):
        return
    partitions = sorted((b["rows"], b["currency"]) for b in witness["books"])
    if partitions != sorted((c["physical"], c["currency"]) for c in rust["chains"]):
        return
    return dict(kind=queue.BALANCE_PROOF, version=POLICY, source_sha256=original.digest,
                rows=rust["rows"], steps=rust["rows"] - len(partitions), breaks=0,
                amounts=len(set(region.cells[2])), order="per_ledger", rivals=0,
                columns=dict(amount=2, direction=3, balance=4, balance_before=7),
                fields=sorted(set(scope["region_fields"]) & set(queue.RULE_FIELDS)), evidence=rust)


@contextmanager
def install():
    controlled()
    previous = queue.balance_rule

    def with_explicit_before(region, fields, profile):
        standard = previous(region, fields, profile)
        offer = _ACTIVE.get()
        if standard[0] or offer is None or "direction" not in fields:
            return standard
        proof = _proof(offer.case, offer.upload, offer.scope(), region)
        if proof is None or _canonical(proof) != offer.proof:
            return standard
        return {"direction": 3}, proof

    queue.balance_rule = with_explicit_before
    try:
        yield
    finally:
        queue.balance_rule = previous


def offer(case, view):
    """Only the application response to an ordinary, rules-first preview is used here."""
    controlled()
    if not view.get("ready_evidence") or int(view["case_id"]) != int(case) or view["mapping"].get("direction"):
        return
    upload = view["import_id"]
    layout = queue._layout(case, upload, view)
    if not layout:
        return
    session, manifest, revision, members, regions, _, cells = layout
    if len(cells) != 1 or len(regions) != 1 or len(members) != 1 or not queue._live(case, upload, revision):
        return
    (member, header), fields, *_ = cells[0]
    last = queue._region_ends(manifest, view["table_summary"]).get((member, header))
    if member != members[0] or header != 1 or not last or "direction" not in fields:
        return
    fields = tuple(sorted(fields))
    scope = dict(source_sha256=session["sha256"], member_path=member, header_row=1,
                 region_last_row=last, preview_revision=revision, region_fields=fields)
    region = queue._whole_region(case, upload, scope)
    if not region:
        return
    if queue.balance_rule(region, fields, imports._table_profile(session))[0]:
        return
    proof = _proof(case, upload, scope, region)
    if proof:
        return Offer(int(case), upload, analysis_snapshot.revision(case), revision, session["sha256"],
                     sha256(_canonical(view).encode()).hexdigest(), member, last, fields, _canonical(proof))


def read(case, upload):
    controlled()
    session = imports._session(case, upload)
    data = json.loads(session["request_json"] or "{}")
    entries = decisions.frozen(data)
    require(len(entries) == 1, "no unique frozen column")
    entry = entries[0]
    step = entry["decision"]
    proof = step["proof"]
    require(entry["decided_by"] == "rule" and entry["basis"] == decisions.RULE and not entry["model_suggested"]
            and entry["field"] == "direction" and entry["column"] == 3 and step["admission"] == "auto"
            and step["first"] == [] and step["review"] is None and proof["version"] == POLICY
            and step["scope"]["source_sha256"] == session["sha256"] == proof["source_sha256"],
            "inconsistent rule origin")
    with imports._source(session, snapshot=True) as stream:
        raw = Original(stream.read(), session["sha256"])
    require(evaluate("direction", [raw]).get("proof") == proof["evidence"], "source changed")
    return step


def adopt(case, view, permit):
    """All revalidation and repreview writes share the real application's rollback boundary."""
    controlled()
    with db.transaction():
        require(isinstance(permit, Offer) and permit.case == int(case) and permit.upload == view["import_id"]
                and permit.view == sha256(_canonical(view).encode()).hexdigest()
                and permit.analysis == analysis_snapshot.revision(case), "stale case or view")
        require(queue._live(case, permit.upload, permit.revision) and offer(case, view) == permit, "stale proof")
        token = _ACTIVE.set(permit)
        try:
            scope = permit.scope()
            region = queue._whole_region(case, permit.upload, scope)
            prefix = f"{permit.revision[:12]}:0:1"
            chosen = queue._balance_ruled(case, permit.upload, permit.revision, prefix, scope, region.headings,
                                          imports._table_profile(imports._session(case, permit.upload)), region=region)
            require(chosen == {"direction": 3}, "rule refused")
            refreshed = queue._admit_rules(case, permit.upload, view, permit.revision, [prefix + ":direction"])
        finally:
            _ACTIVE.reset(token)
        step = read(case, permit.upload)
        require(_canonical(step["proof"]) == permit.proof and refreshed["table_summary"]["accepted"] ==
                step["proof"]["rows"], "incomplete repreview")
        request = json.loads(imports._session(case, permit.upload)["request_json"])
        refreshed["automatic"] = view.get("automatic") is True and not queue._waits(view, refreshed, request)
        return refreshed
