"""Imported synthetic money reaches graph totals only after full validation."""

from funds_assertions import unresolved_funds
from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_table_financial_mapping import table_bytes


def test_imported_refund_signed_amount_and_gaps_keep_graph_money_exact(client, make_case):
    cid = make_case("Synthetic financial graph contract")
    source = table_bytes(["date", "account", "counterparty account", "direction", "amount", "currency", "memo"], [
        ["2026-01-01 10:00:00", "SYN-A", "SYN-B", "out", "100.05", "CNY", "payment"],
        ["2026-01-02 10:00:00", "SYN-A", "SYN-B", "out", "0.02", "USD", "payment"],
        ["2026-01-03 10:00:00", "SYN-A", "SYN-B", "in", "0.33", "CNY", "退款"],
        ["2026-01-04 10:00:00", "SYN-A", "SYN-B", "in", "-100.05", "CNY", "退款"],
        ["2026-01-05 10:00:00", "SYN-A", "SYN-B", "out", "", "CNY", "missing amount"],
        ["", "SYN-A", "SYN-B", "out", "2.34", "CNY", "missing time"],
    ])
    first = preview(client, cid, source)
    assert (first["table_summary"]["accepted"], first["table_summary"]["unresolved"]) == (3, 3)
    first_job = complete(client, cid, first)
    assert first_job["stage"] == "done" and first_job["result"]["ok"] == 3
    signed = table_bytes(["date", "account", "counterparty account", "signed amount/分", "currency"], [
        ["2026-01-06 10:00:00", "SYN-A", "SYN-B", "-234", "CNY"],
        ["2026-01-07 10:00:00", "SYN-A", "SYN-B", "345", "CNY"],
    ])
    second = complete(client, cid, preview(client, cid, signed, "synthetic-signed.csv"))
    assert second["stage"] == "done" and second["result"]["ok"] == 2
    flows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    assert len(flows) == 6
    financial = [row for row in flows if not row["source_ledger"]]
    assert len(financial) == 5
    ledger = [row for row in flows if row["source_ledger"]]
    assert [(row["payer_account"], row["payee_account"], row["amount"]) for row in ledger] == [("SYN-B", "SYN-A", "-100.05")]
    assert all(row["trade_time"] and row["amount"] != "0.00" for row in flows)
    ids = [int(row["id"]) for row in flows]
    tracked = client.post("/api/track", json={"case_id": cid, "flow_ids": ids})
    assert tracked.status_code == 200, tracked.text
    response = client.get("/api/graph", params={"case_id": cid})
    assert response.status_code == 200, response.text
    graph = response.json()
    assert sorted(graph["tracked_ids"]) == sorted(ids)
    assert sorted(flow_id for edge in graph["edges"] for flow_id in edge["ids"]) == sorted(ids)
    edges = {(edge["source"], edge["target"]): edge for edge in graph["edges"]}
    assert set(edges) == {("SYN-A", "SYN-B"), ("SYN-B", "SYN-A")}
    outward = edges[("SYN-A", "SYN-B")]
    assert outward["cnt"] == 3 and outward["total"] is None
    assert outward["funds"] == unresolved_funds(3, ("CNY", "102.39"), ("USD", "0.02"))
    assert outward["amount_totals"] == [{"currency": "CNY", "amount": '102.39'}, {"currency": "USD", "amount": '0.02'}]
    reverse = edges[("SYN-B", "SYN-A")]
    assert (reverse["cnt"], reverse["total"]) == (2, '3.78')
    assert reverse["funds"] == unresolved_funds(2, ("CNY", "3.78"))
    assert reverse["amount_totals"] == [{"currency": "CNY", "amount": '3.78'}]
    records = client.get(f"/api/v1/cases/{cid}/sources/{first['import_id']}/report").json()["items"]
    # 进 with a negative amount and no balance contradicts itself, whatever its memo says: it stays open under that name.
    assert [record["reason_code"] for record in records[3:]] == ["sign_direction_conflict", "missing_amount", "missing_time"]
    assert all(record["disposition"] == "unresolved" for record in records[3:])
    assert records[3]["flow_id"] == ledger[0]["id"]
    assert all(record["flow_id"] is None for record in records[4:])


def test_graph_summary_lines_keep_a_stable_order_across_reads(client, make_case):
    cid = make_case("Synthetic graph summary lines")
    summaries = ["Zulu", "Bravo", "Alpha", "Bravo", "中文摘要", "002", "001", "alpha"]
    source = table_bytes(["date", "account", "counterparty account", "direction", "amount", "currency", "memo"], [
        [f"2026-01-{i:02} 10:00:00", "SYN-A", "SYN-B", "out", "0.01", "CNY", memo]
        for i, memo in enumerate(summaries, 1)
    ])
    job = complete(client, cid, preview(client, cid, source))
    assert job["result"]["ok"] == len(summaries)
    rows = client.get(f"/api/v1/cases/{cid}/flows").json()["items"]
    ids = [int(row["id"]) for row in rows]
    assert client.post("/api/track", json={"case_id": cid, "flow_ids": ids}).status_code == 200
    for _ in range(2):
        edge, = client.get("/api/graph", params={"case_id": cid}).json()["edges"]
        assert edge["summaries"] == ["001", "002", "Alpha", "Bravo", "Zulu", "alpha", "中文摘要"]
        assert edge["ids"] == sorted(ids)
        assert edge["amount_totals"] == [{"currency": "CNY", "amount": "0.08"}]
