import pytest
from test_trace_retained_balance import _waiting, _dated_book, _PLAIN
from test_proven_destinations import imported, trace, rows_by, statement, A, B, C, D, E


@pytest.mark.parametrize("unit", ["CNY", "USD", None])
@pytest.mark.parametrize("first", [True, False])
def test_a_receipt_waits_for_possible_cancelling_movements(client, make_case, unit, first):
    cid = make_case("Synthetic pending")
    imported(client, cid, _dated_book(*_PLAIN[int(first):]), "book.csv")
    client.post("/api/main-accounts", json={"case_id": cid, "account": A}).raise_for_status()
    incoming = rows_by(client, cid)[B, A, "100.00"]
    outgoing = rows_by(client, cid)[A, C, "100.00"]
    rows = [("2026-05-19 10:30:00", "7.00", "CNY")]
    if unit:
        rows.append(("2026-05-19 10:40:00", "7.00", unit))
    source = _waiting(*rows).replace(b"2025-01-02", b"2027-01-02")
    batch = imported(client, cid, source, "waiting.csv")
    found = []
    for direction, anchor in (("target", incoming), ("source", outgoing)):
        client.delete("/api/graph", params={"case_id": cid}).raise_for_status()
        found.append(trace(client, cid, anchor, direction=direction)["picked_ids"])
    assert found == ([[], []] if unit == "CNY" else [[outgoing], [incoming]])
    client.delete(f"/api/batches/{batch['result']['batch_id']}", params={"case_id": cid}).raise_for_status()
    assert trace(client, cid, incoming)["picked_ids"] == [outgoing]


@pytest.mark.parametrize("peer,blocked", [(A[-4:], True), (E, False)])
def test_an_untimed_round_trip_may_name_the_account_by_its_last_digits(client, make_case, peer, blocked):
    case = make_case("Synthetic counterparty suffix")
    imported(client, case, _dated_book(*_PLAIN), "ledger.csv")
    client.post("/api/main-accounts", json={"case_id": case, "account": A}).raise_for_status()
    ids = rows_by(client, case)
    credit, debit = ids[B, A, "100.00"], ids[A, C, "100.00"]
    imported(client, case, statement(D, ("2026-02-01 10:00:00", E, "出", "3.00"),
                                     ("", peer, "进", "7.00"), ("", peer, "出", "7.00")), "other.csv")
    picked = []
    for direction, anchor in (("target", credit), ("source", debit)):
        client.delete("/api/graph", params={"case_id": case}).raise_for_status()
        picked.append(trace(client, case, anchor, direction=direction)["picked_ids"])
    assert picked == ([[], []] if blocked else [[debit], [credit]])


def test_retained_attachment_stays_visible_without_cancelling_a_real_posting(client, database, make_case):
    from app import ledger_navigation
    from test_intake_resilience import directory, csv_bytes, complete
    cid = make_case("Synthetic inventory and unread statement")
    observed = [("folder/a.csv", csv_bytes()), ("folder/说明.jpg", b"\xff\xd8synthetic"),
                ("folder/damaged.xlsx", b"not an Excel workbook")]
    view = directory(client, cid, observed).raise_for_status().json()
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    assert client.get(f"/api/v1/cases/{cid}/stats").raise_for_status().json()["import_coverage"]["unresolved_records"] == 2
    gaps = database.q_raw("""select r.reason_code from import_records r
        join import_members m using(case_id,source_id,member_path)
        where r.case_id=? and r.disposition='unresolved' and m.role='attachment' order by 1""", [cid])
    assert gaps == [{"reason_code": "intake_member_unreadable"}, {"reason_code": "unsupported_attachment"}]
    assert len(ledger_navigation.waiting_rows(cid)) == 1
    batch = job["result"]["batch_id"]
    assert len(ledger_navigation.waiting_rows(cid, batch_id=batch)) == 1
    client.delete(f"/api/batches/{batch}", params={"case_id": cid}).raise_for_status()
    assert not ledger_navigation.waiting_rows(cid)
