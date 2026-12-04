"""A rule-proven destination is checked against its original before adoption (F32), through the public API.

The product reads the destination's original row and the column its
counterparty came from, with the same verdict as the manual check. The
result is written back to the record: when the original supports it the
record is verified, with no request from the review. The manual check stays
for viewing and gives the same answer.
"""
from test_counterparty_terminals import LI, WANG, ZHANG, statement as terminal_statement
from test_counterparty_terminals import imported as terminal_imported
from test_proven_destinations import A, B, C, D, imported, rows_by, statement, trace


def record(client, cid, anchor, flow_id):
    review = client.get(f"/api/context/{anchor}", params={"case_id": cid, "canvas_id": 0, "x": 5, "review": "true"})
    assert review.status_code == 200, review.text
    token = review.json()["review"]["token"]
    response = client.get(f"/api/context/{anchor}/record/{flow_id}", params={"case_id": cid},
                          headers={"X-FundsTrace-Review": token})
    assert response.status_code == 200, response.text
    return response.json(), token, review.json()["analysis_revision"]


def test_a_proven_destination_is_verified_without_a_request(client, make_case):
    cid = make_case("SYN verified destination")
    imported(client, cid, statement(A, ("2026-05-07 09:00:00", B, "进", "100.00"),
                                    ("2026-05-07 10:00:00", C, "出", "30.00"),
                                    ("2026-05-07 11:00:00", D, "出", "100.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    anchor, destination = ids[(B, A, "100.00")], ids[(A, D, "100.00")]
    assert trace(client, cid, anchor)["picked_ids"] == [destination]
    value, token, revision = record(client, cid, anchor, destination)
    written = value["verification"]
    assert (written["business_status"], written["evidence_status"], written["candidate"]) == (
        "verified", "supported", "account")
    assert (written["citation"]["source_row"], written["citation"]["column"]) == (4, 4)
    # The manual check of the same column agrees; another column is refuted and stays pending.
    path = f"/api/context/{anchor}/record/{destination}/verify"
    body = {"case_id": cid, "analysis_revision": revision, "candidate": "account", "citation": written["citation"]}
    same = client.post(path, json=body, headers={"X-FundsTrace-Review": token})
    assert same.status_code == 200, same.text
    assert (same.json()["business_status"], same.json()["evidence_status"]) == ("verified", "supported")
    wrong = client.post(path, json={**body, "citation": {**written["citation"], "column": 5}},
                        headers={"X-FundsTrace-Review": token})
    assert (wrong.json()["business_status"], wrong.json()["evidence_status"]) == ("pending", "refuted")
    # An unproved candidate was never adopted, so nothing was written for it.
    assert record(client, cid, anchor, ids[(A, C, "30.00")])[0].get("verification") is None


def test_a_terminal_without_a_counterparty_column_stays_pending(client, make_case):
    cid = make_case("SYN terminal verification")
    terminal_imported(client, cid, terminal_statement(
        ["2026-03-03 09:00:00", ZHANG, "张三", WANG, "王五", "进", "100.00", "CNY", "转入"],
        ["2026-03-03 10:00:00", ZHANG, "张三", "", "", "出", "80.00", "CNY", "ATM取现"],
        ["2026-03-03 12:00:00", ZHANG, "张三", LI, "李四", "出", "20.00", "CNY", "转账"],
    ))
    client.post("/api/main-accounts", json={"case_id": cid, "account": ZHANG})
    ids = rows_by(client, cid)
    anchor = ids[(WANG, ZHANG, "100.00")]
    assert set(trace(client, cid, anchor)["picked_ids"]) == {ids[(ZHANG, "", "80.00")], ids[(ZHANG, LI, "20.00")]}
    cash = record(client, cid, anchor, ids[(ZHANG, "", "80.00")])[0]["verification"]
    assert (cash["business_status"], cash["evidence_status"]) == ("pending", "insufficient")
    account = record(client, cid, anchor, ids[(ZHANG, LI, "20.00")])[0]["verification"]
    assert account["business_status"] == "verified"


def test_a_package_round_trip_derives_the_same_dots_and_marks(client, make_case):
    """The two derived tables stay out of .fundcase; a restore derives them again (ruling 5)."""
    from test_proven_destinations import E, graph
    cid = make_case("SYN derived tracing state")
    imported(client, cid, statement(A, ("2026-05-10 09:00:00", B, "进", "100.00"),
                                    ("2026-05-10 10:00:00", D, "出", "100.00"),
                                    ("2026-05-10 11:00:00", E, "进", "50.00"),
                                    ("2026-05-10 12:00:00", C, "出", "50.00"),
                                    ("2026-05-10 13:00:00", D, "出", "50.00")), "a.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A})
    ids = rows_by(client, cid)
    proven_anchor, open_anchor = ids[(B, A, "100.00")], ids[(E, A, "50.00")]
    traced = client.post("/api/track/bulk", json={"case_id": cid, "flow_ids": [int(proven_anchor), int(open_anchor)],
                                                   "direction": "target", "x": 5})
    assert traced.status_code == 200, traced.text

    def state(case):
        rows = {key: value for key, value in rows_by(client, case).items()}
        names = {value: key for key, value in rows.items()}
        value = graph(client, case)
        dots = sorted(names[item["anchor_id"]] for item in value["trace_pending"])
        anchor = rows[(B, A, "100.00")]
        marks = {}
        for flow_id in map(str, value["tracked_ids"]):
            if flow_id != anchor:
                written = record(client, case, anchor, flow_id)[0].get("verification")
                marks[names[flow_id]] = written and written["business_status"]
        return sorted(names[str(key)] for key in value["tracked_ids"]), dots, marks

    before = state(cid)
    assert before == (sorted([(B, A, "100.00"), (A, D, "100.00"), (E, A, "50.00")]), [(E, A, "50.00")],
                      {(A, D, "100.00"): "verified", (E, A, "50.00"): None})
    package = client.get(f"/api/cases/{cid}/export")
    assert package.status_code == 200
    restored = client.post("/api/cases/import", files={"file": ("derived.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    tracked, dots, marks = state(restored.json()["case_id"])
    # Membership and the undecided step's dot are derived again without a trace.
    assert (tracked, dots) == before[:2]
    # The mark is checked again too, but a package carries no original bytes
    # ("source_files": "not_included"), so the restored record cannot be
    # verified against its original: it reads pending, never a copied verdict.
    assert marks == {**before[2], (A, D, "100.00"): "pending"}
    restored_ids = rows_by(client, restored.json()["case_id"])
    written = record(client, restored.json()["case_id"], restored_ids[(B, A, "100.00")],
                     restored_ids[(A, D, "100.00")])[0]["verification"]
    assert (written["evidence_status"], written["reason"]) == ("insufficient", "original_unavailable")
