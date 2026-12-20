"""The order printed by the bank is independent of the arithmetic of a balance chain."""
import pytest

from test_event_import import csv_rows
from test_folder_evidence import accepted
from test_principal_book_model import book_row, import_books
from test_trace_proof_grades import _review


def _postings(last, orders):
    rows = []
    for order, (clock, payer, payee, balance, ref) in zip(orders, [
        ("09:59:55", "A", "B", "100.00", "source"),
        ("10:00:00.100000", "B", "X", "0.00", "first"),
        ("10:00:00.200000", "Y", "B", "100.00", "refill"),
        (last, "B", "C", "0.00", "last"),
    ], strict=True):
        row = book_row("B", payer, payee, "100.00", balance, 0, order, ref)
        row["交易时间"] = f"2026-01-01 {clock}+00:00"
        rows.append(row)
    return rows


def _read(client, cid, rows):
    ids = import_books(client, cid, rows)
    source, first, refill, last = (ids[f"SYN-B-{name}"]["id"] for name in ("source", "first", "refill", "last"))
    card = _review(client, cid, source)
    evidence = {g["ids"][0]: g["evidence"] for g in card["suggestions"]["targets"]}
    return evidence[first], evidence[last], card["review"]["principal"]["target"], (source, first, refill, last)


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("last", ["10:00:00", "10:00:00.300000"])
def test_declared_order_excludes_only_the_impossible_reverse(client, make_case, last, reverse):
    # Both print directions fit the balance differences. Only 1,2,3,4
    # respects the original sequence. Posting 2 empties the account.
    rows = _postings(last, [1, 2, 3, 4])
    first, final, principal, ids = _read(client, make_case(), rows[::-1] if reverse else rows)
    assert first["conditional_group_share"] == {"min": "100.00", "max": "100.00"}
    assert first["other_entries"] == {side: {"count": 0, "amount": "0.00"} for side in ("in", "out")}
    assert final["conditional_group_share"] == {"min": "0.00", "max": "0.00"}
    end = "10:00:00.999999" if last == "10:00:00" else last
    assert final["interval"] == {"basis": "utc", "start": "2026-01-01 09:59:55", "end": f"2026-01-01 {end}"}
    assert final["other_entries"] == {side: {"count": 1, "amount": "100.00"} for side in ("in", "out")}
    assert set(final["evidence_row_ids"]) == set(ids)
    assert final["attribution_status"] == "unknown"
    assert principal["ledger_count"] == 4
    assert principal["conditions"]["no_overdraft"] is False
    assert "credit_availability_unknown" in principal["limitations"]
    assert {item["id"]: (item["min"], item["max"]) for item in principal["targets"]} == {
        ids[1]: ("100.00", "100.00"), ids[3]: ("0.00", "0.00")}


@pytest.mark.parametrize("last,orders", [
    ("10:00:00.300000", ["", "", "", ""]),  # No independent order rules out the reverse.
    ("10:00:00.300000", [1, 2, "", ""]),    # The neighbouring 4,3,2 run still closes backwards.
    ("10:00:00", [1, 2, 2, 4]),             # Not a unique sequence.
    ("10:00:00", [1, 3, 2, 4]),             # .200 cannot precede .100 even under a shared second.
    ("10:00:00.050000", [1, 2, 3, 4]),      # The final debit is explicitly earlier than the refill.
])
def test_unproved_or_incompatible_order_does_not_certify_a_share(client, make_case, last, orders):
    _, final, principal, _ = _read(client, make_case(), _postings(last, orders))
    assert final["conditional_group_share"] is None
    assert not final["checks"]["interval_records"]
    assert not principal["targets"]


def test_an_overlapping_second_needs_a_common_posting_scope(client, make_case):
    # Either entry could come first. With an opening of 100 the debit
    # can precede the receipt, with an opening of zero it must follow.
    cid = make_case()
    credit, debit = _postings("10:00:00.300000", [1, 2, 3, 4])[:2]
    credit["交易时间"] = "2026-01-01 10:00:00+00:00"
    accepted(client, cid, [("one.csv", csv_rows([credit])), ("two.csv", csv_rows([debit]))], scope_bank=None)
    rows = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).raise_for_status().json()
    [source] = [row["id"] for row in rows["items"] if row["trade_no"] == "SYN-B-source"]
    card = _review(client, cid, source)
    [group] = card["suggestions"]["targets"]
    assert group["evidence"]["conditional_group_share"] is None
    assert not card["review"]["principal"]["target"]["targets"]
