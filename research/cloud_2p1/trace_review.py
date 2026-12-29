"""Reread a real registered synthetic trace window through a scoped production tool."""
from hashlib import sha256
import json
import sys

from . import synthetic
from .domain_review import review, status, strings
from .lifecycle import check, snapshot


def exercise(client):
    from app import analysis_snapshot, db
    from app.services.decisions import card_queue, claims, evidence, evidence_trace, trace_route
    from test_cross_source_support import register, withdraw
    from test_proven_destinations import A, B, C, D, rows_by
    from test_trace_proof_grades import ledger
    from . import cards

    status(trace_route.MODEL_PATH is False, "reassess the production path")
    case = int(check(client.post("/api/cases", json={"name": "synthetic-window"}))["id"])
    blob = ledger(900, ("2026-05-01 09:00:00", B, "进", "100.03"),
                  ("2026-05-01 10:00:00", C, "出", "20.01"), ("2026-05-01 11:00:00", D, "出", "30.02"))
    source = register(client, case, ("ledger.csv", blob), timeout=180)
    check(client.post("/api/main-accounts", json={"case_id": case, "account": A}))
    ids = rows_by(client, case)
    anchor = int(ids[B, A, "100.03"])
    targets = [str(ids[A, C, "20.01"]), str(ids[A, D, "30.02"])]
    before = snapshot(client, case)
    with db.transaction():
        revision = analysis_snapshot.revision(case)
    scope = dict(case_id=case, analysis_revision=revision, anchor_id=str(anchor), record_ids=targets)
    window = trace_route._read(case, anchor, revision)
    status(window and window.material and [str(r["id"]) for r in window.rows[1:]] == targets, "window")
    settled = trace_route.rule_result(case, window)
    status(trace_route.settled_range(settled), "expected a rule-only result")
    proof = settled["proof"]
    status((proof["lower"], proof["upper"]) == ("40.03", "50.03"), "wrong fixed joint interval")
    # The rule has already resolved this question. Probe separately what
    # the unconnected review interface receives. It has no publish callback.
    question = evidence_trace._question(scope)
    options = {"R1": "仅原第4行的出账全部来自本笔", "R2": "仅原第5行的出账全部来自本笔",
               "ALL": "原第4、5行的全部出账均来自本笔",
               "RANGE": "原第4、5行只能给出条件区间，不认定唯一去向"}
    choices, _ = card_queue._offer("", options)
    dossier, rows = evidence_trace.destination_dossier(question, choices)
    packet = cards.card(dossier, choices, trace_route._QUESTION)
    status(packet is not None and len(rows) == 3 and [r.line for r in rows] == [3, 4, 5], "coverage")
    inquiry = evidence_trace.destination_inquiry(dossier, choices, "DEFER")

    def active():
        return analysis_snapshot.revision(case) == revision

    def reread():
        with db._lock:
            if not active():
                return None
            current = trace_route._read(case, anchor, revision)
            if not current or current.digest != window.digest or current.cited != window.cited:
                return None
            answer, failure = trace_route._assess(case, current.rows, current.verdicts)
            return answer, current, failure

    def verify(code):
        current = reread()
        if not current or current[0] is None:
            return claims.Verified("insufficient")
        status(current[0]["result"] == "range" and current[0]["proof"] == proof, "changed conclusion")
        return claims.Verified("supported" if code == "RANGE" else "refuted", claim="TRACE-INTERVAL")

    tools = {"route_bounds": evidence_trace.route_bounds(reread)}
    schemas = {name: tool.target_schema for name, tool in tools.items()}
    finding = tools["route_bounds"].run(scope, {})
    status(not finding.truncated and len(finding.cited) == 3 and "40.03至50.03" in finding.text,
           "missing whole-window read")
    print("registered mixed interval and all three locators", file=sys.stderr, flush=True)

    def decide(provider):
        return card_queue._answer(provider, packet.text, packet.question, choices, dossier.digest,
                                  tools, schemas, scope, active, verify, inquiry=inquiry, rows=rows)

    verdict = {"answer": "RANGE", "confidence": .93, "basis": ["R0", "R1", "R2"], "excluded": []}
    report, seen, _, result = review(packet, [("R1", .9131), ("R2", .8321)], "RANGE",
                                     [("route_bounds", {})], verdict, inquiry.spec.procedure, decide)
    status(finding.text in tuple(strings(seen[2]["messages"])) and
           report["delivered"] == [sha256(finding.text.encode()).hexdigest()], "bounds forwarding")
    status(result.review_gate.reason == "review_vote_unmeasured" and result.counts.get("review_cited") == 1,
           "bounds evidence admission")
    status(before == snapshot(client, case), "review changed business state")
    status(withdraw(client, case, source) == 200 and not active(), "revision unchanged after withdrawal")
    try:
        tools["route_bounds"].run(scope, {})
    except evidence.Unavailable:
        pass
    else:
        raise AssertionError("withdrawn range still readable")
    report.update(inactive_production_path=True, rule_first=True, joint=[proof["lower"], proof["upper"]],
                  rows=[r.line for r in rows], rivals=sorted(dossier.rivals), cited=result.counts["review_cited"],
                  stale_denials=1, post_review_change=False, source_sha256=sha256(blob).hexdigest())
    return report


if __name__ == "__main__":
    with synthetic.fresh_client() as client:
        print(json.dumps(exercise(client), indent=2, ensure_ascii=False))
