"""An independent posting sequence can rule out a second closing print order."""
import pytest

from test_event_import import csv_rows
from test_folder_evidence import accepted
from test_mirror_closed_side_rule import _reopen
from test_principal_book_model import book_row, import_books
from test_proven_destinations import graph, trace
from test_trace_proof_grades import _review


_BOOK = [
    ("B", "Y", "1.00", "0.00"),
    ("A", "B", "100.00", "100.00"),
    ("B", "C", "100.00", "0.00"),
    ("D", "B", "10.00", "10.00"),
    ("B", "E", "9.00", "1.00"),
]


def _import(client, cid, book, orders, *, rotate=2, reverse=False, utc=True, signed=False):
    rows = []
    for index, ((payer, payee, amount, balance), number) in enumerate(zip(book, orders, strict=True), 1):
        row = book_row("B", payer, payee, amount, balance, index, number, str(index))
        if utc:
            row["交易时间"] += "+00:00"
        if signed:
            row["收付标志"] = "进" if payee == "B" else "出"
        rows.append(row)
    printed = rows[rotate:] + rows[:rotate]
    records = import_books(client, cid, printed[::-1] if reverse else printed)
    account = records["SYN-B-2"]["self_account"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    return [records[f"SYN-B-{i}"]["id"] for i in range(1, len(rows) + 1)]


@pytest.mark.parametrize("rotate,reverse,orders,proven,whole", [
    (0, False, "12345", True, True),
    (2, False, "12345", True, True),
    (2, True, "12345", True, True),
    (2, False, [""] * 5, False, False),
    # 5,1,2 still closes in the full ledger. It cannot reverse 2 and 3.
    (2, False, ["", 2, 3, "", ""], True, False),
    (2, False, [1, "", "", 4, ""], True, False),
    (2, False, [1, "", "", "", 5], True, True),
    (2, False, ["", "", "", 4, 5], False, False),
    (2, False, ["", "", "", 5, 4], False, False),
    (2, False, [1, "", "", "", 1], False, False),
    (2, False, "12245", False, False),
    (2, False, "13245", False, False),
    # Reversing the printout cannot make contradictory witnesses reliable.
    (2, True, ["", "", "", 5, 4], False, False),
    # Even a valid comparison across the cut cannot reconcile these
    # other numbers in the same scope (an inversion or a duplicate).
    (2, False, [1, "", "", 5, 4], False, False),
    (2, False, [1, "", "", 4, 4], False, False),
    # A blank between the debit and the last witness does not hide an inversion.
    (2, True, ["", "", 5, "", 4], False, False),
])
def test_printed_cycle_against_posting_numbers(client, make_case, rotate, reverse, orders, proven, whole):
    # By time, 0 + 100 - 100 = 0, then +10 -9 = 1. The rotated print
    # also closes: 0 + 10 - 9 - 1 + 100 = 100. Only a comparison across
    # the cut can disprove it, even when neither endpoint has a number.
    cid = make_case()
    _, credit, debit, _, _ = _import(client, cid, _BOOK, orders, rotate=rotate, reverse=reverse)
    principal = _review(client, cid, credit)["review"]["principal"]["target"]
    if whole:
        [paid] = [item for item in principal["targets"] if item["id"] == debit]
        assert (paid["min"], paid["max"]) == ("100.00", "100.00")
    else:
        assert not principal["targets"]
    forward = trace(client, cid, credit)
    backward = trace(client, cid, debit, "source")
    for detail, other in ((forward, debit), (backward, credit)):
        assert detail["decision"] == ({"status": "proven", "rule": "exact_amount"} if proven else
                                      {"status": "pending", "rule": "order_unknown"})
        assert detail["picked_ids"] == ([other] if proven else [])
    pending = graph(client, cid)["trace_pending"]
    assert {(p["anchor_id"], p["direction"]) for p in pending} == (
        set() if proven else {(credit, "target"), (debit, "source")})


@pytest.mark.parametrize("fourth,proven", [(4, True), (6, False)])
def test_partial_copy_cannot_hide_a_conflicting_witness(client, make_case, fourth, proven):
    # The copy repeats only 5 and 1 across the cut. The full book also
    # has 4 before 5, contradicted by a posting number of 6 on row 4.
    cid = make_case()
    orders = [1, "", "", fourth, 5]
    _, credit, debit, _, _ = _import(client, cid, _BOOK, orders)
    partial = []
    for index in (5, 1):
        row = book_row("B", *_BOOK[index - 1], index, orders[index - 1], str(index))
        row["交易时间"] += "+00:00"
        partial.append(row)
    _, receipt = accepted(client, cid, [("partial.csv", csv_rows(partial))], scope_bank=None)
    assert (receipt["ok"], receipt["rows_dup"]) == (0, 2)
    for anchor, other, direction in ((credit, debit, "target"), (debit, credit, "source")):
        result = trace(client, cid, anchor, direction)
        assert result["decision"]["rule"] == ("exact_amount" if proven else "order_unknown")
        assert result["picked_ids"] == ([other] if proven else [])


@pytest.mark.parametrize("direction,orders,broken,proven", [
    ("target", [""] * 6, False, False), ("source", [""] * 6, False, False),
    ("target", "123456", False, True), ("source", "123456", False, True),
    ("target", ["", "", "", "", 6, 5], False, False),
    ("source", ["", "", "", "", 6, 5], False, False),
    ("target", ["", "", "", "", 6, 5], True, True),
    # On the source side 4,2,3 alone still closes: 0 + 40 + 60 = 100.
    # Only the independent numbers on 2 and 4 exclude that shorter run.
    ("source", ["", "", "", "", 6, 5], True, False),
    ("source", ["", 2, "", 4, 6, 5], True, True),
])
def test_split_amount_obeys_the_same_order(client, database, make_case, direction, orders, broken, proven):
    cid = make_case()
    if direction == "target":
        legs = [("A", "B", "100.00", "100.00"), ("B", "C", "40.00", "60.00"), ("B", "X", "60.00", "0.00")]
    else:
        legs = [("A", "B", "40.00", "40.00"), ("X", "B", "60.00", "100.00"), ("B", "C", "100.00", "0.00")]
    rows = [_BOOK[0], *legs, *_BOOK[-2:]]
    if broken:
        # The last witness leaves 1.01. No closing print order can now
        # put the first 1.00 debit (balance 0) immediately after it.
        rows[-1] = ("B", "E", "8.99", "1.01")
    ids = _import(client, cid, rows, orders, rotate=2 if direction == "target" else 3, reverse=direction == "source")
    anchor, expected = (ids[1], ids[2:4]) if direction == "target" else (ids[3], ids[2:0:-1])
    result = trace(client, cid, anchor, direction, x=1)
    assert result["decision"]["rule"] == ("exact_sum" if proven else "order_unknown")
    assert result["picked_ids"] == (expected if proven else [])
    if not proven:
        _reopen(database)
        [step] = _review(client, cid, anchor)["review"]["trace_steps"]
        assert step["status"] == "pending" and "proof" not in step
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]


@pytest.mark.parametrize("orders,signed,proven", [
    ([""] * 5, True, False), ("12345", True, True), ("12345", False, False),
    (["", "", "", 5, 4], True, False),
])
def test_balance_route_checks_intervening_witnesses(client, make_case, orders, signed, proven):
    # The debit spends 20 of the only 100 available. The later 90 - 89
    # leaves exactly the 1 needed to start the other block in print order.
    cid = make_case()
    rows = [*_BOOK[:2], ("B", "C", "20.00", "80.00"), ("D", "B", "10.00", "90.00"),
            ("B", "E", "89.00", "1.00")]
    _, credit, debit, _, _ = _import(client, cid, rows, orders, utc=False, signed=signed)
    result = trace(client, cid, credit)
    assert result["picked_ids"] == ([debit] if proven else [])
    [step] = _review(client, cid, credit)["review"]["trace_steps"]
    if proven:
        assert step["rule"] == "verified_balance_route"
        assert step["proof"]["lower"] == step["proof"]["upper"] == "20.00"
    else:
        assert step["status"] == "pending" and "proof" not in step
