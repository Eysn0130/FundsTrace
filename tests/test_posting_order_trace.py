"""An independent posting sequence can rule out a second closing print order."""
import pytest

from test_cross_source_support import supports, withdraw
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


def _import(client, cid, book, orders, *, rotate=2, reverse=False, utc=True, signed=False, layout=None):
    rows = []
    for index, ((payer, payee, amount, balance), number) in enumerate(zip(book, orders, strict=True), 1):
        row = book_row("B", payer, payee, amount, balance, index, number, str(index))
        if utc:
            row["交易时间"] += "+00:00"
        if signed:
            row["收付标志"] = "进" if payee == "B" else "出"
        rows.append(row)
    printed = [rows[i - 1] for i in layout] if layout else rows[rotate:] + rows[:rotate]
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


@pytest.mark.parametrize("direction,fourth,copy,proven", [
    ("target", 6, [""], False), ("source", 6, [4], False), ("target", 6, [6], False),
    # A single 6 in another file cannot contradict 5 in the original.
    # When the copy itself also states 5, its own 6,5 is a contradiction.
    ("source", 4, [6], True), ("target", 4, [6, 5], False),
])
def test_duplicate_witness_preserves_each_sources_counterevidence(
        client, database, make_case, direction, fourth, copy, proven):
    cid = make_case()
    _, credit, debit, witness, _ = _import(client, cid, _BOOK, [1, "", "", fourth, 5])
    anchor, peer = (credit, debit) if direction == "target" else (debit, credit)
    initial = trace(client, cid, anchor, direction)
    assert initial["picked_ids"] == ([peer] if fourth == 4 else [])
    rows = []
    for i, order in enumerate(copy, 4):
        row = book_row("B", *_BOOK[i - 1], i, order, str(i))
        row["交易时间"] += "+00:00"
        rows.append(row)
    _, receipt = accepted(client, cid, [("copy.csv", csv_rows(rows))], scope_bank=None)
    assert (receipt["ok"], receipt["rows_dup"]) == (0, len(copy))
    assert supports(client, cid, witness) == 2
    _reopen(database)
    view = graph(client, cid)
    assert not view["trace_stale"]
    assert set(view["tracked_ids"]) == ({int(anchor), int(peer)} if proven else {int(anchor)})
    assert view["trace_pending"] == ([] if proven else [
        {"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}])
    [step] = _review(client, cid, anchor)["review"]["trace_steps"]
    assert step["rule"] == ("exact_amount" if proven else "order_unknown")
    if not proven:
        assert "proof" not in step
    assert withdraw(client, cid, receipt) == 200
    assert supports(client, cid, witness) == 1
    assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), *map(int, initial["picked_ids"])}


@pytest.mark.parametrize("orders,reverse,broken,proven", [
    ([2, "", "", 4, 5, 3], False, False, False),
    ([2, "", "", 4, 5, 3], True, False, False),
    ([2, "", "", 4, 5, 7], False, False, True),
    ([2, "", "", 4, 5, 3], True, True, True),
    # The long alternative violates 4 < 5 < 7, but 3,4,5,1,2 alone remains viable.
    (["", "", "", 4, 5, 7], False, False, False),
    # Only the two extensions together expose 7 before 6 by time.
    ([2, "", "", 4, 5, 7, 6], True, False, False),
])
def test_short_and_extended_competing_runs(client, make_case, orders, reverse, broken, proven):
    # Both chronological order and 6,3,4,5,1,2 run from 1 to 100.
    # The last credit by time would fund debit 3 in the latter reading.
    sixth = ("X", "B", "98.99", "99.99") if broken else ("X", "B", "99.00", "100.00")
    book = [*_BOOK, sixth]
    layout = [6, 3, 4, 5, 1, 2]
    if len(orders) == 7:
        book.append(("B", "Z", "20.00", "80.00"))
        layout.append(7)
    cid = make_case()
    ids = _import(client, cid, book, orders, reverse=reverse, layout=layout)
    for anchor, peer, direction in ((ids[1], ids[2], "target"), (ids[2], ids[1], "source")):
        step = trace(client, cid, anchor, direction)
        assert step["decision"] == ({"status": "proven", "rule": "exact_amount"} if proven else
                                    {"status": "pending", "rule": "order_unknown"})
        assert step["picked_ids"] == ([peer] if proven else [])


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


@pytest.mark.parametrize("direction", ["target", "source"])
@pytest.mark.parametrize("order", ["123456", "126453", "1236745", "1234544"])
def test_complete_sequence_can_change_the_payment_or_the_competition(client, database, make_case, direction, order):
    from decimal import Decimal
    from test_trace_unposted_competition import _step

    # In the first book 2 pays either 3 or 6. In the second book even
    # the order of 1,2,3 agrees, but 6 can join 3 before another credit.
    book = [*_BOOK[:3], ("D", "B", "40.00", "40.00"), ("E", "B", "60.00", "100.00"),
            ("B", "F", "100.00", "0.00")]
    opening = Decimal(1)
    if len(order) == 7:
        opening = Decimal(101)
        book = [("B", "Y", "1.00", "100.00"), ("A", "B", "100.00", "200.00"), ("B", "C", "100.00", "100.00"),
                ("D", "B", "40.00", "140.00"), ("B", "E", "40.00", "100.00"), ("B", "F", "100.00", "0.00"),
                ("G", "B", "100.00", "100.00")]
    # Even when 4,6,7 share a number, 6,7,4 is an admissible reading.
    reading_by_number = sorted(range(len(book)), key=("1236745" if order == "1234544" else order).__getitem__)
    assert [order[i] for i in reading_by_number] == sorted(order)
    for reading in (range(len(book)), reading_by_number):
        balance = opening
        for index in reading:
            _, to, amount, after = book[index]
            balance += Decimal(amount) if to == "B" else -Decimal(amount)
            assert balance == Decimal(after)

    cid = make_case()
    _, credit, debit, *_ = _import(client, cid, book, order, rotate=0)
    anchor, peer = (credit, debit) if direction == "target" else (debit, credit)
    result = trace(client, cid, anchor, direction, x=1)
    if order == "123456":
        assert result["picked_ids"] == [peer]
        proof = _step(client, cid, anchor)["proof"]
        assert (proof["score"], proof["certain"]) == (100, "100.00")
        return
    assert not result["picked_ids"]
    assert result["decision"] == {"status": "pending", "rule": "order_unknown"}
    _reopen(database)
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    view = graph(client, cid)
    assert view["tracked_ids"] == [int(anchor)]
    assert view["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}]
    assert _step(client, cid, anchor) == {"direction": direction, "status": "pending", "rule": "order_unknown"}
    if order == "126453":
        assert not _review(client, cid, credit, limit=1)["review"]["principal"]["target"]["targets"]


def test_independent_payment_keeps_its_bounds_after_a_disputed_cycle(client, make_case):
    from test_trace_unposted_competition import _step

    cid = make_case()
    # The last three rows form an independent segment. Of the 27 paid,
    # at most 5 can come from the balance before this receipt.
    rows = [*_BOOK[:3], ("D", "B", "40.00", "40.00"), ("E", "B", "60.00", "100.00"),
            ("B", "F", "100.00", "0.00"), ("B", "G", "1.00", "5.00"),
            ("H", "B", "27.00", "32.00"), ("B", "J", "27.00", "5.00")]
    ids = _import(client, cid, rows, "126453789", rotate=0)
    assert trace(client, cid, ids[1])["decision"]["rule"] == "order_unknown"
    assert trace(client, cid, ids[-2])["picked_ids"] == [ids[-1]]
    proof = _step(client, cid, ids[-2])["proof"]
    assert (proof["lower"], proof["upper"], proof["certain"]) == ("22.00", "27.00", "22.00")


@pytest.mark.parametrize("direction", ["target", "source"])
@pytest.mark.parametrize("numbers", [(1, 2, "", "", 5, 3), ("", "", "", "", 5, 3)])
@pytest.mark.parametrize("excerpt", [False, True])
def test_blank_postings_can_bridge_a_disputed_cut(client, database, make_case, direction, numbers, excerpt):
    from decimal import Decimal
    from test_trace_unposted_competition import _step

    # Neither the debit at 3 nor the next credit at 4 has a number.
    # Both orders use all six original balances and end at zero. The
    # second respects every written rank and spends the 100 at F, not C.
    book = [*_BOOK[:3], ("D", "B", "40.00", "40.00"), ("E", "B", "60.00", "100.00"),
            ("B", "F", "100.00", "0.00")]
    alternative = [1, 2, 6, 4, 5, 3]
    written = [numbers[i - 1] for i in alternative if numbers[i - 1]]
    assert written == sorted(written)
    for order in (range(1, 7), alternative):
        balance = Decimal("1")
        for i in order:
            _, to, amount, after = book[i - 1]
            balance += Decimal(amount) if to == "B" else -Decimal(amount)
            assert balance == Decimal(after)
    cid = make_case()
    ids = _import(client, cid, book, [""] * len(book) if excerpt else numbers, rotate=0)
    anchor, peer = (ids[1], ids[2]) if direction == "target" else (ids[2], ids[1])

    def reopen_and_refresh():
        from app import account_identity

        _reopen(database)
        account_identity.ensure_all()
        assert account_identity.wait_idle(90)
        refresh = client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
        assert not refresh.json()["trace_stale"]

    if excerpt:
        # With only rows 5 and 6, neither the anchor nor its immediate
        # neighbours have the excerpt among their own source registrations.
        assert trace(client, cid, anchor, direction)["picked_ids"] == [peer]
        rows = []
        for i, number in enumerate(numbers, 1):
            if number:
                row = book_row("B", *book[i - 1], i, number, str(i))
                row["交易时间"] += "+00:00"
                rows.append(row)
        _, receipt = accepted(client, cid, [("excerpt.csv", csv_rows(rows))], scope_bank=None)
        assert (receipt["ok"], receipt["rows_dup"]) == (0, len(rows))
        # Re-evaluate the saved request without a new trace.
        reopen_and_refresh()
        assert graph(client, cid)["tracked_ids"] == [int(anchor)]
        assert _step(client, cid, anchor) == {"direction": direction, "rule": "order_unknown", "status": "pending"}
    result = trace(client, cid, anchor, direction, x=1)
    assert not result["picked_ids"] and result["decision"]["rule"] == "order_unknown"
    _reopen(database)
    assert graph(client, cid)["tracked_ids"] == [int(anchor)]
    assert _step(client, cid, anchor) == {"direction": direction, "rule": "order_unknown", "status": "pending"}
    assert not _review(client, cid, ids[1], limit=1)["review"]["principal"]["target"]["targets"]
    if excerpt:
        assert withdraw(client, cid, receipt) == 200
        reopen_and_refresh()
        assert set(graph(client, cid)["tracked_ids"]) == {int(anchor), int(peer)}
        assert _step(client, cid, anchor)["proof"]["certain"] == "100.00"


@pytest.mark.parametrize("copy", [(1,), (1, 2), (101, 102), (2, 1)])
def test_only_relative_comparisons_in_a_copy_can_revoke_a_payment(client, database, make_case, copy):
    from test_trace_unposted_competition import _step

    cid = make_case()
    _, credit, debit, *_ = _import(client, cid, _BOOK, "12345", rotate=0)
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    extract = []
    for index, rank in enumerate(copy, 2):
        row = book_row("B", *_BOOK[index - 1], index, rank, str(index))
        row["交易时间"] += "+00:00"
        extract.append(row)
    _, receipt = accepted(client, cid, [("extract.csv", csv_rows(extract))], scope_bank=None)
    assert (receipt["ok"], receipt["rows_dup"]) == (0, len(copy))
    _reopen(database)
    expected = [] if copy == (2, 1) else [debit]
    assert set(graph(client, cid)["tracked_ids"]) == {int(credit), *map(int, expected)}
    assert trace(client, cid, credit)["picked_ids"] == expected
    step = _step(client, cid, credit)
    if expected:
        assert step["proof"]["certain"] == "100.00"
    else:
        assert step["rule"] == "order_unknown" and "proof" not in step
    assert withdraw(client, cid, receipt) == 200
    _reopen(database)
    assert _step(client, cid, credit)["proof"]["certain"] == "100.00"


@pytest.mark.parametrize("second", ["123456", "126453"])
def test_second_physical_order_column_can_disprove_the_first(client, database, make_case, second):
    import csv
    import io
    from test_trace_unposted_competition import _step

    cid = make_case()
    rows = [*_BOOK[:3], ("D", "B", "40.00", "40.00"), ("E", "B", "60.00", "100.00"),
            ("B", "F", "100.00", "0.00")]
    sheet = [book_row("B", *row, i, str(i), str(i)) for i, row in enumerate(rows, 1)]
    data = io.StringIO(newline="")
    writer = csv.writer(data)
    writer.writerow([*sheet[0], "记账顺序号"])
    for row, number in zip(sheet, second, strict=True):
        writer.writerow([*row.values(), number])
    accepted(client, cid, [("book.csv", data.getvalue().encode("utf-8-sig"))], scope_bank=None)
    records = client.get(f"/api/v1/cases/{cid}/flows", params={"granularity": "observations"}).json()["items"]
    by_serial = {r["trade_no"]: r for r in records}
    credit, debit = by_serial["SYN-B-2"], by_serial["SYN-B-3"]
    client.post("/api/main-accounts", json={"case_id": cid, "account": credit["self_account"]}).raise_for_status()
    result = trace(client, cid, credit["id"])
    _reopen(database)
    step = _step(client, cid, credit["id"])
    if second == "123456":
        assert result["picked_ids"] == [debit["id"]]
        assert (step["proof"]["score"], step["proof"]["certain"]) == (100, "100.00")
    else:
        assert not result["picked_ids"] and step["rule"] == "order_unknown" and "proof" not in step
