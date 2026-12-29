"""Add a verified, unambiguous issuer witness to the existing 120-second mirror rule.

Only the registered synthetic declaration contract can authorize this extension.
Keep the standard application in charge of the fold, counts, rules UI and overrides.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import json

from app import analysis_snapshot, db, event_resolution, mirror_pairs as pairs
from app.services import tracing
from app.services.decisions import evidence_pair

from . import scopes
from .composition import controlled
from .engine import evaluate
from .inventory import Incomplete, check_flows, digest, ensure, inventory

POLICY = "reciprocal_issuer_complete_v1"


@dataclass(frozen=True)
class Witness:
    scope: scopes.Scope
    payer: int
    receiver: int
    ids: frozenset


def _witness(case, sources):
    current = inventory(case, sources)
    result = evaluate("issuer", current.originals)
    ensure(result["status"] == "supported", result.get("reason"))
    proof = result["proof"]
    n = len(current.by_id)
    ensure(3 <= n <= evidence_pair.MAX_ITEMS and proof["positions"] == n, "outside rival scope")
    observed = check_flows(case, current, "issuer")
    a, b = current.id(proof["payer"]), current.id(proof["receiver"])
    excluded = {current.id(e["position"]) for e in proof["excluded"]
                if e["basis"] == "distinct_issuer_event" and e["column"] == 12}
    ensure(len(excluded) == n-2 and excluded == observed.keys() - {a, b}, "partial competition")
    ensure(not db.q_raw("select 1 from mirror_decisions where case_id=?", [case]), "prior judgment")
    group = evidence_pair.load(case, sorted(observed))
    raw = evidence_pair.originals(case, group.records)
    ensure(raw and raw.keys() == observed.keys(), "original unavailable")
    declared = event_resolution.declared_references(case, sorted(observed))
    ensure(declared.keys() == observed.keys(), "unregistered declaration")
    wanted = ("SYN-BANK", "SYN-CLEAR", "SYN-PAY")
    references = {}
    for ident, (member, row) in current.by_id.items():
        cells = current.cells[member, row]
        # The archive and the independent parser must agree on all columns including blanks.
        locator, _, values = raw[ident]
        headings = current.originals[member].data.decode().splitlines()[0].split(",")
        ensure(locator["source_id"] == sources[member].upload and locator["source_row"] == row
               and values == [[i, h, c] for i, (h, c) in enumerate(zip(headings, cells, strict=True), 1)],
               "different registered cells")
        ensure(declared[ident] == {wanted: {cells[11]}} and pairs._evident_serial(cells[7]), "issuer conflict")
        references[ident] = cells[11]
    ensure({i for i, ref in references.items() if ref == references[a]} == {a, b}
           and len(set(references.values())) == n-1, "rival event repeated")
    candidates = {r["id"]: r for r in pairs._rule_candidates(case)}
    ensure(candidates.keys() == observed.keys() and not pairs._precision(case, list(candidates.values()))
           and pairs._meets("120s", candidates[a], candidates[b])
           and pairs._rule_key(candidates[a]) == pairs._rule_key(candidates[b])
           and candidates[a]["trade_time"] <= candidates[b]["trade_time"], "not a 120-second pair")
    scope = scopes.Scope(case, POLICY, tuple(sources), current.seal, digest(proof))
    return Witness(scope, a, b, frozenset(observed))


def _pending(case, proof):
    groups = db.q_raw("select * from mirror_groups where case_id=?", [case])
    ensure(len(groups) == 1 and not groups[0]["oversize"] and groups[0]["candidates_complete"]
           and groups[0]["verdict"] is None and groups[0]["question"] == "same_transfer", "not pending")
    key = groups[0]["group_key"]
    members = db.q_raw("select flow_id,side from mirror_group_members where case_id=? and group_key=?", [case, key])
    ensure({r["flow_id"]: r["side"] for r in members} ==
           {i: "payer" if i == proof.payer else "payee" for i in proof.ids}, "incomplete live rivals")
    ensure(pairs._group_pairs(case, key).find(proof.payer, proof.receiver) is not None, "not adjacent")
    ensure(not db.q_raw("select 1 from mirror_pairs where case_id=?", [case]), "already folded")
    facts = json.loads(groups[0]["facts_json"])
    ensure(not any(facts.get(k) for k in ("reciprocal_balance_gaps", "ambiguous_accounts", "number_reused")),
           "unresolved conflict")


def offer(case, sources):
    controlled()
    try:
        with db._lock:
            revision = analysis_snapshot.revision(case)
            proof = _witness(case, sources)
            _pending(case, proof)
            ensure(revision == analysis_snapshot.revision(case), "stale")
            return scopes.Grant(revision, proof.scope)
    except Incomplete:
        return None


@contextmanager
def install():
    controlled()
    standard = pairs.proved

    def with_issuer(case_id, held=frozenset(), apart=frozenset(), classes=None, reasons=None, census=None,
                    withheld=None, *, proof_order=None, balance_conflicts=None, waiting=None):
        conflicts = set() if balance_conflicts is None else balance_conflicts
        unresolved = set() if withheld is None else withheld
        found = standard(case_id, held, apart, classes, reasons, census, unresolved,
                         proof_order=proof_order, balance_conflicts=conflicts, waiting=waiting)
        if found or held or apart or conflicts or not unresolved:
            return found
        scope = scopes.get(case_id, POLICY)
        if not scope:
            return found
        try:
            witness = _witness(case_id, scope.sources)
            ensure(witness.scope == scope and witness.ids == unresolved, "changed rivals")
            classes = classes or pairs._Classes(case_id)
            ensure(not classes.retired and not classes.members and not any(classes.reversals), "prior resolution")
            rows = {row["id"]: row for row in pairs._rule_candidates(case_id, classes.books)}
            ensure(rows.keys() == witness.ids, "other ledger")
            ensure(not (pairs.reused_numbers(case_id, flow_ids=sorted(rows)) & witness.ids), "reused number")
        except Incomplete:
            return found
        pair = (witness.payer, witness.receiver)
        ordered = [(classes.rep(i), (False, rows[i]["trade_time"])) for i in pair]
        # The ordinary ordering and rebuild still own which observation carries the money.
        return pairs._keeping([("120s", *ordered)], classes)

    pairs.proved = with_issuer
    try:
        yield
    finally:
        pairs.proved = standard


def read(case):
    scope = scopes.get(case, POLICY)
    ensure(scope, "no issuer scope")
    proof = _witness(case, scope.sources)
    ensure(scope == proof.scope, "stale issuer proof")
    ids = {proof.payer, proof.receiver}
    stored = db.q_raw("select flow_id,kept_id,peer_id,rule from mirror_pairs where case_id=?", [case])
    ensure(len(stored) == 2 and {r["flow_id"] for r in stored} == ids and
           all({r["peer_id"], r["flow_id"]} == ids and r["rule"] == "120s" for r in stored)
           and len({r["kept_id"] for r in stored}) == 1 and stored[0]["kept_id"] in ids,
           "fold differs")
    conclusions = pairs.rule_pairs(case, sorted(proof.ids))
    ensure(conclusions.keys() == ids and all(r["same_serial"] and "参考号相同" in r["statement"]
                                            for r in conclusions.values()), "rule not visible")
    return proof


def adopt(case, permit):
    """No human or model decision. A real rebuild and revision change, or no changes."""
    controlled()
    with db.case_headroom("pair_decision", case), tracing.following(case), db._lock, db.transaction():
        ensure(isinstance(permit, scopes.Grant) and permit.scope.case == case and
               permit.revision == analysis_snapshot.revision(case) and permit == offer(case, permit.scope.sources),
               "stale issuer grant")
        scopes.bind(permit.scope)
        ensure(pairs.rebuild(case), "rebuild refused")
        analysis_snapshot.invalidate(case, refresh_source_index=False)
        return read(case)
