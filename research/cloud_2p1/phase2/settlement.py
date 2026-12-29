"""Sanitized application evidence for live comparisons, independent of synthetic outcomes."""
from . import fresh, postings
from .engine import require

LAST = "cold_after_final_withdrawal"


def column(sample, answer, proof):
    require(proof["sha256"] == sample.identity()["digests"][0], "different import source")
    if proof["status"] == "withheld":
        require(set(proof) == {"status", "sha256"}, "unreported mapping")
        return set()
    require(proof["actor"] == "rule" and proof["version"] == "explicit_before_by_ledger_v1"
            and proof["totals"] == answer["totals"] and proof["rows"] == len(answer["rows"]),
            "unverified automatic import")
    return {"rollback","case","source","region","stale","commit","repeat","cold",
            "cold_repeat","stale_withdraw","withdraw","cold_empty"}


def issuer(sample, answer, proof):
    positions = {(i,n) for i,raw in enumerate(sample.bodies)
                 for n in range(2,len(raw.decode().splitlines())+1)}
    require(proof["sources"] == sample.identity()["digests"] and proof["rows"] == len(positions)
            and not proof["reversed"], "issuer inventory changed")
    checks = {"cold","stale_withdraw","withdraw","cold_remaining","withdraw_all"}
    if proof["status"] == "withheld":
        require(not proof["folds"] and not proof["extension"], "unreported fold")
        return checks
    endpoints = [answer["payer"],answer["receiver"]]
    require(proof["folds"] == [endpoints] and proof["other"] == answer["rivals"]
            and positions == set(map(tuple, [*endpoints,*proof["other"]]))
            and len(proof["other"])+2 == len(positions)
            and proof["totals"] == [{"currency":k,"amount":v} for k,v in sorted(answer["totals"].items())],
            "issuer answer incomplete")
    if proof["extension"]:
        checks.update({"rollback","stale","rebuild","complete_census"})
    else:
        require(not proof["other"], "rivals omitted")
    return checks


def window(sample, answer, proof):
    require(proof["sources"] == sample.identity()["digests"]
            and proof["manifest_sha256"] == sample.identity()["manifest_sha256"]
            and proof["postings"] == postings.describe(list(postings.statement(sample.bodies[0]))),
            "irreconcilable statement")
    checks = {"automatic_owner","all_postings","cold_postings","stale_withdraw",
              "withdraw","cold_empty","duplicate_withdraw"}
    if proof["status"] == "withheld":
        require(proof["reason"] and not set(proof).intersection(("joint","selected","targets","rule")),
                "unreported allocation")
        return checks | {"source_reopened","refused","cold_refused"}
    targets = [{key:row[key] for key in ("id","bounds","amount")} for row in answer["targets"]]
    drawn = [p["id"] for p in targets] if answer["kind"] == "destination" else []
    require(proof["original_limit"] is None and proof["rows"] == len(sample.ids) == len(targets)+1
            and proof["selected"] == drawn and proof["targets"] == targets
            and all(proof[f] == answer[f] for f in ("currency","kind","joint")), "different trace")
    return checks | {"whole_ledger","review","graph","cold","repeat","rollback","stale","scope_retired"}


def check(sample, record):
    """Cross-check the actual application output before any access to the scoring commitment."""
    answer, proof = record["answer"], record["receipt"]
    status = answer["status"]
    require(status == proof["status"] and status in ("supported","withheld"), "wrong result class")
    require(status == "supported" or answer == {"status":"withheld"}, "unexpected conclusion")
    expected = {"direction":column,"issuer":issuer,"window":window}[sample.kind](sample,answer,proof)
    require(len(proof.get("checks",[])) == len(expected) and set(proof.get("checks",[])) == expected
            and record["checks"] == [*proof.get("checks",[]),LAST], "missing lifecycle check")
    return fresh.digest(fresh.binary(answer))
