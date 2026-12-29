"""Exercise the dormant correspondence interface without enabling its model path."""
from hashlib import sha256
import json
import sys

from . import books, synthetic
from .domain_review import review, status, strings
from .lifecycle import check, snapshot


def paired(client):
    from app import analysis_snapshot, db, mirror_pairs
    from app.services.decisions import card_queue, claims, evidence, evidence_pair, pair_group
    from test_cross_source_support import register, withdraw
    from . import cards, pairing, wire

    status(pair_group.MODEL_PATH is False, "reassess the production path")
    files = books.pairs()["p02"]
    case = int(check(client.post("/api/cases", json={"name": "synthetic-rivals"}))["id"])
    receipts = [register(client, case, (f"book{index}.csv", books.csv(rows)), timeout=180)
                for index, rows in enumerate(files)]
    members = [r["flow_id"] for s in receipts for r in s["rows"].values()]
    status(len(members) == len(set(members)) == 3, "missing competing flow")
    before = snapshot(client, case)
    status(all(r["mirror_peer_id"] is None for r in before["rows"].values()), "pre-existing fold")
    with db.transaction():
        revision = analysis_snapshot.revision(case)
    binding = {"case_id": case, "analysis_revision": revision, "member_ids": members,
               "policy": mirror_pairs.POLICY, "group_key": mirror_pairs.group_key(members)}
    group = evidence_pair._read(binding, neighbours=False)
    original = evidence_pair.originals(case, group.records)
    status([r.id for r in group.records] == members, "identity order")
    options = {f"R{i}": f"收方账本 #{i}，原第 {original[int(r.id)][0]['source_row']} 行"
               for i, r in enumerate(group.records, 1) if i > 1}
    choices, _ = card_queue._offer("", options)
    dossier, rows = evidence_pair.dossier(case, group, 0, choices)
    packet = cards.card(dossier, choices, pair_group._QUESTION)
    status(packet is not None, "incomplete question")
    inquiry = evidence_pair.inquiry(dossier, "R1", choices, card_queue._ABSTAIN)
    status(set(dossier.rivals) == {"row:R2", "row:R3", "two:separate", "outside:rows"}, "rivals")
    tools = {"compare_cells": evidence_pair.TOOLS["compare_cells"]}
    schemas = {"compare_cells": evidence_pair.schema("compare_cells", len(members))}
    steps = [("compare_cells", {"record": 1, "other": n}) for n in (2, 3)]
    expected = []
    for name, args in steps:
        found = tools[name].run(binding, args)
        status(found.cited and not found.truncated, "missing full comparison")
        expected.append(found.text)

    def refuse(change):
        try:
            tools["compare_cells"].run({**binding, **change}, steps[0][1])
        except evidence.Unavailable:
            return True
        return False

    status(all(refuse(change) for change in ({"analysis_revision": "stale"}, {"member_ids": members[:2]},
                                              {"case_id": case + 1000})), "foreign comparison")
    votes = [("R2", .9131), ("R3", .8321)]

    def decide(provider, *, precheck=False):
        def active():
            return evidence_pair._revision(case) == revision
        def verify(code):
            if (not active() or evidence_pair.originals(case, group.records) != original
                    or pairing.check(files)["pairs"]):
                raise AssertionError("changed standing")
            return claims.Verified("insufficient", claim="PAIR-SAME", reason="proof_failed")
        return card_queue._answer(provider, packet.text, packet.question, choices, dossier.digest,
                                  tools, schemas, binding, active, verify, inquiry=inquiry, rows=rows,
                                  precheck=precheck)

    # Normal precheck must stop both first calls when no choice can be proved.
    with wire.scripted(votes) as (native, captured):
        status(decide(native, precheck=True) == "proof_failed" and not any(captured.values()),
               "unnecessary model delivery")
    # Below, expressly probe only the interface, keeping write grants absent.
    print("complete dossier and precheck", file=sys.stderr, flush=True)
    verdict = {"answer": "DEFER", "confidence": .92, "basis": ["R1"], "excluded": []}
    report, seen, _, result = review(packet, votes, "DEFER", steps, verdict, inquiry.spec.procedure, decide)
    status(result.review_gate.reason == "review_abstained", "abstention")
    for index, text in enumerate(expected):
        status(text in tuple(strings(seen[index+2]["messages"])), "original not forwarded")
    status(report["delivered"] == [sha256(t.encode()).hexdigest() for t in expected], "comparison digest")
    status(before == snapshot(client, case), "review changed business state")
    status(withdraw(client, case, receipts[0]) == 200 and refuse({}), "stale after withdrawal")
    status(withdraw(client, case, receipts[1]) == 200 and snapshot(client, case)["count"] == 0,
           "pair cleanup")
    report.update(rivals=sorted(dossier.rivals), precheck_deliveries=0, stale_denials=4,
                  comparisons_forwarded=2, inactive_production_path=True, post_review_change=False)
    return report


if __name__ == "__main__":
    with synthetic.fresh_client() as client:
        print(json.dumps(paired(client), indent=2, ensure_ascii=False))
