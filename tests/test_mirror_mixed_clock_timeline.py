"""A "same" verdict folds money, not clocks: mixed time bases stay unplayable."""
from test_cross_source_support import register
from test_ledger_mirror_pairs import ledger, listing
from test_mirror_pending_groups import decide

A, B = "SYN-A-0001", "SYN-B-0002"


def projection(client, cid, **window):
    response = client.post("/api/canvas/investigation/time", json={"case_id": cid, **window})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_same_verdict_across_time_bases_keeps_the_timeline_unavailable(client, make_case):
    cid = make_case("Synthetic mixed clock verdict")
    register(client, cid, ledger("payer.csv", [f"2026-01-02T09:00:00Z,{A},{B},借,100.00,900.00"]))
    register(client, cid, ledger("payee.csv", [f"2026-01-02 11:10:00,{B},{A},贷,100.00,600.00"]))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    graph = client.get("/api/graph", params={"case_id": cid}).json()
    [group] = graph["mirror_pending"]
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"], edge["time_basis"]) == (2, "200.00", "mixed")
    before = projection(client, cid)
    assert before["summary"]["time_basis"] == "mixed" and before["timeline"] == []

    assert decide(client, cid, group, "same").status_code == 200
    [edge] = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
    assert (edge["cnt"], edge["total"], edge["time_basis"], edge["tmin"], edge["tmax"]) == (1, "100.00", "mixed", None, None)

    after = projection(client, cid)
    summary = after["summary"]
    # One transfer of 100.00, but its two observations still share no clock.
    assert after["transaction_count"] == 1 and summary["amount_totals"] == [{"currency": "CNY", "amount": "100.00"}]
    assert (summary["time_basis"], summary["time_ordering"], summary["scope_time_basis"]) == ("mixed", "unknown", "mixed")
    assert (after["time_min"], after["time_max"]) == (None, None)
    assert after["timeline"] == []
    [projected] = after["edges"]
    assert (projected["time_basis"], projected["tmin"], projected["tmax"]) == ("mixed", None, None)
    [flow] = after["flows"]
    assert sorted(item["trade_time_basis"] for item in flow["provenance"]) == ["unqualified", "utc"]
    # Path research reads the same loader and must report the same basis.
    paths = client.post("/api/canvas/investigation/paths", json={
        "case_id": cid, "start_account": A, "end_account": B}).json()
    assert paths["summary"]["time_basis"] == "mixed"
    [path] = paths["paths"]
    [step] = path["steps"]
    # The step counts one transfer; its two observations give no common range.
    assert (step["funds"]["count"]["upper"], step["first_time"], step["last_time"]) == (1, None, None)


def test_a_same_verdict_within_one_basis_stays_playable(client, make_case):
    cid = make_case("Synthetic single clock verdict")
    register(client, cid, ledger("payer.csv", [f"2026-01-02 11:00:00,{A},{B},借,100.00,900.00"]))
    # Five days on: past the three-day rule (F35), so the pair waits for the user.
    register(client, cid, ledger("payee.csv", [f"2026-01-07 11:10:00,{B},{A},贷,100.00,600.00"]))
    ids = [int(item["id"]) for item in listing(client, cid)["items"]]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    [group] = client.get("/api/graph", params={"case_id": cid}).json()["mirror_pending"]
    assert decide(client, cid, group, "same").status_code == 200
    after = projection(client, cid)
    assert after["summary"]["time_basis"] == "unqualified"
    assert [item["time"] for item in after["timeline"]] == ["2026-01-02 11:00:00"]
    [path] = client.post("/api/canvas/investigation/paths", json={"case_id": cid, "start_account": A, "end_account": B}).json()["paths"]
    assert (path["steps"][0]["first_time"], path["steps"][0]["last_time"]) == ("2026-01-02 11:00:00", "2026-01-02 11:00:00")
