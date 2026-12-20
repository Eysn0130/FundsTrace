"""Distant mirror clocks do not clip the evidence the dialog was opened to verify."""
import pytest

from test_ledger_mirror_pairs import listing
from test_mirror_closed_side_rule import _reopen
from test_mirror_pending_groups import confirm_local_pair, decide
from test_mirror_recheck_fixes import modal_groups
from test_proven_destinations import A, B, C, E, imported, statement, trace
from test_trace_direction_contradicted import _book
from test_trace_review import review
from test_trace_route_split_block import _FORCED, _LATER


@pytest.mark.parametrize("split", [False, True])
def test_deferred_mirror_opens_its_actual_ledger_evidence_even_in_a_small_window(client, make_case, database, split):
    cid = make_case()
    rows = ([*_FORCED[:3], *_LATER, _FORCED[-1]] if split else
            [*_FORCED[:2], *_LATER, ("10:00:00", C, "出", "100.03", "0.00")])
    rows += [(f"{i:02d}:00:00", E, "进", "1.00", str(50 + i - 16)) for i in range(17, 24)]
    imported(client, cid, _book(*rows), "own.csv")
    imported(client, cid, statement(B, ("2026-05-24 09:00:00", A, "出", "100.03")), "payer.csv")
    ids = {r["raw_self_account"]: r["id"] for r in listing(client, cid)["items"]
           if r["amount"] == "100.03" and r["raw_payee_account"] == A}
    confirm_local_pair(client, cid, [ids[A], ids[B]])
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    chosen = trace(client, cid, ids[A])["picked_ids"]
    assert chosen and trace(client, cid, ids[B])["picked_ids"] == chosen
    _reopen(database)
    for count in (1, 5, 50):
        view = review(client, cid, ids[B], x=count)
        [step] = view["review"]["trace_steps"]
        assert step["row_ids"] == chosen and step["proof"]["certain"] == ("50.03" if split else "100.03")
        assert view["anchor"]["id"] == ids[B]
        assert view["review"]["principal"]["target"]["status"] == "unknown"
        shown = {r["id"]: r for r in view["rows"]}
        assert {ids[B], ids[A], *chosen} <= shown.keys()
        # The destination tab filters by role. The clicked and actual
        # ledger entries are both part of the evidence of this step.
        assert all("target" in shown[key]["review_roles"] for key in (ids[B], ids[A]))
        own_view = review(client, cid, ids[A], x=count)
        visible = {row["id"] for row in own_view["rows"] if "target" in row["review_roles"]}
        assert {ids[A], *chosen} <= visible
        for key in chosen:
            assert "target" in shown[key]["review_roles"]
            original = client.get(f"/api/context/{ids[B]}/record/{key}", params={"case_id": cid},
                                  headers={"X-FundsTrace-Review": view["review"]["token"]})
            assert original.status_code == 200 and original.json()["originals"][0]["cells"]
    [group] = modal_groups(client, cid, ids[B])
    decide(client, cid, group, "separate").raise_for_status()
    assert client.get(f"/api/context/{ids[B]}/record/{chosen[0]}", params={"case_id": cid},
                      headers={"X-FundsTrace-Review": view["review"]["token"]}).status_code == 409
    assert all(step.get("proof", {}).get("certain") != "50.03"
               for step in review(client, cid, ids[B], x=1)["review"]["trace_steps"])
