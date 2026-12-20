"""A disputed card can reveal a competing posting, never bind its two claimants."""
import csv

import pytest

from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import counted, listing, track_all
from test_mirror_closed_side import GAP_BEFORE, _cell, _render
from test_mirror_closed_side_rule import _reopen
from test_mirror_second_review import HEAD, book

CARD = "6222000000000123"
SPLIT = "6222-0000 0000　0123"
FIRST = "SYN-00941-A"
THIRD = "SYN-Z09"


def _books(client, cid, currency, *, short=False):
    # Only the second debit of each of the first two books states the shared card.
    # With the gap before the run, only B closes and A must chain across the two debits.
    if short:
        # Bookends one day away support the 120s proof, not a three-day closure.
        cells = [_cell(n, [(10, 13)], days=1) for n in range(941, 944)]
    else:
        cells = [_cell(n, [(0, 3), (45, 48)], extra=GAP_BEFORE) for n in range(941, 944)]
    for name, data in _render(cells).items():
        head, *rows = csv.reader(data.decode().splitlines())
        for row in rows:
            row[head.index("币种")] = currency
        if name.startswith("A"):
            head.append("本方卡号")
            for row in rows:
                shared = row[9].endswith("-P0" if short else "-P1") and row[1] != cells[-1].account("A")
                row.append(CARD if shared else "62220000000" + row[1].split("-")[1])
        register(client, cid, book(name, rows, head=head))
    track_all(client, cid)  # Later evidence stays off the canvas.
    return cells


def _check(client, cid, cells, waiting, count, amounts):
    items = listing(client, cid)["items"]
    ids = {row["trade_no"]: row["id"] for row in items}
    graph = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()
    dots = {frozenset(g["member_ids"]) for g in graph["mirror_pending"]}
    expected_dots, expected_peers = set(), {}
    for cell in cells:
        members = set()
        for row in cell.rows:
            if row.side != "payer":
                continue
            paid, received = ids[row.serial], ids[f"SYN-{cell.number:05d}-R{row.transfer}"]
            members.update((paid, received))
            if cell.number not in waiting:
                expected_peers[paid], expected_peers[received] = received, paid
        if cell.number in waiting:
            expected_dots.add(frozenset(members))
    totals = [{"currency": key, "amount": value} for key, value in sorted(amounts.items())]
    assert counted(client, cid) == (count, totals, len(expected_peers) // 2)
    assert dots == expected_dots
    assert {r["id"]: r["mirror_peer_id"] for r in items if r["mirror_peer_id"]} == expected_peers
    for row in items:
        if row["trade_no"].startswith("SYN-X"):
            assert row["mirror_role"] is None
            for side in ("payer", "payee"):
                if row[f"raw_{side}_account"] in (CARD, SPLIT):
                    assert row[f"{side}_account"] not in (FIRST, "SYN-00942-A")


def _round_trip(client, database, cid, cells, batch, waiting, count, amounts, *, initial=(30, "CNY", "1824.00")):
    _check(client, cid, cells, waiting, count, amounts)
    _reopen(database)
    _check(client, cid, cells, waiting, count, amounts)
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    n, currency, total = initial
    _check(client, cid, cells, set(), n, {currency: total})


@pytest.mark.parametrize("heading,number,status,unit,waiting,count,amounts", [
    ("对方卡号", CARD, "1", "CNY", {941, 942}, 36, {"CNY": "3064.00"}),
    ("对方账号", SPLIT, "1", "CNY", {941, 942}, 36, {"CNY": "3064.00"}),
    ("对方卡号", SPLIT, "02", "CNY", {941, 942}, 35, {"CNY": "3031.00"}),
    ("对方账号", CARD, "02", "CNY", {941, 942}, 35, {"CNY": "3031.00"}),
    ("对方账号", FIRST, "1", "CNY", {941}, 34, {"CNY": "2464.00"}),
    ("对方卡号", CARD, "1", "USD", set(), 32, {"CNY": "1824.00", "USD": "40.00"}),
], ids=["card", "split", "pending", "pending-card", "one-owner", "other-currency"])
def test_third_book_inside_run(client, database, make_case, heading, number, status, unit, waiting, count, amounts):
    cid = make_case()
    cells = _books(client, cid, "CNY")
    # 24 bookends of 1 and six pairs of 300. Each contested run restores two 300s.
    _check(client, cid, cells, set(), 30, {"CNY": "1824.00"})
    rows = [[f"2041-03-02 10:00:{sec}", THIRD, "合成丙", number, "", sign, "20", unit,
             f"SYN-X{sec}", "", "", status] for sec, sign in ((15, "贷"), (25, "借"))]
    if status == "02":
        rows.append(["2041-04-30 11:00:01", THIRD, "合成丙", "SYN-O-20", "", "借", "7", "CNY",
                     "SYN-OTHER", "转账", "", "1"])
    head = [heading if h == "对方账号" else h for h in HEAD if h != "余额"]
    batch = register(client, cid, book("third.csv", rows, head=[*head, "交易是否成功"]))
    for n in (2, 3):
        record = batch["rows"][n]
        assert record["reason_code"] == ("unknown_status" if status == "02" else "transaction_valid")
        assert bool(record["flow_id"]) == (status == "1")
    _round_trip(client, database, cid, cells, batch, waiting, count, amounts)


@pytest.mark.parametrize("kind,own,peer,unit,amount,waiting", [
    ("run", THIRD, CARD, None, "20", {941, 942}),
    ("run", FIRST, THIRD, "", "20", {941}),
    ("run", THIRD, FIRST, "CNY", "20", set()),
    ("short", THIRD, SPLIT, "USD", "20", {941, 942}),
    ("short", THIRD, FIRST, None, "20", {941}),
    ("wide", SPLIT, "", "USD", "300", {941, 942}),
    ("wide", FIRST, "", None, "300", {941}),
    ("wide", FIRST, "", "CNY", "300", set()),
], ids=["card-default", "self-blank", "explicit", "short-card", "short-default",
        "wide-card", "wide-default", "wide-explicit"])
def test_foreign_books_and_currency_evidence(client, database, make_case, kind, own, peer, unit, amount, waiting):
    cid = make_case()
    cells = _books(client, cid, "USD", short=kind == "short")
    initial, dollars, per_group = (27, 924, 1) if kind == "short" else (30, 1824, 2)
    _check(client, cid, cells, set(), initial, {"USD": f"{dollars}.00"})
    # Five days out, only a same-direction 300 with a compatible peer can rival the payment.
    day = "07" if kind == "wide" else "02"
    head = [h for h in HEAD if h != "余额"]
    row = [f"2041-03-{day} 10:00:22", own, "合成甲" if own == FIRST else "合成丙", peer, "",
           "借", amount, unit, "SYN-X22", "", "", "1"]
    if unit is None:
        row.pop(head.index("币种"))
        head.remove("币种")
    batch = register(client, cid, book("other.csv", [row], head=[*head, "交易是否成功"]))
    assert batch["rows"][2]["disposition"] == "imported"
    restored = len(waiting) * per_group
    totals = {"USD": f"{dollars + restored * 300 + (int(amount) if unit == 'USD' else 0)}.00"}
    if unit != "USD":
        totals["CNY"] = f"{amount}.00"
    _round_trip(client, database, cid, cells, batch, waiting, initial + 1 + restored, totals,
                initial=(initial, "USD", f"{dollars}.00"))


@pytest.mark.parametrize("counter_column", [False, True], ids=["receipt", "separate-column"])
def test_other_card_on_the_counterparty_side(client, database, make_case, counter_column):
    cid = make_case()
    cells = _books(client, cid, "CNY")
    _check(client, cid, cells, set(), 30, {"CNY": "1824.00"})
    if counter_column:
        # An extra account on this line does not bind the card to that account.
        # Both direct claims still compete, only on this line.
        row = ["2041-03-02 10:00:15", THIRD, "合成丙", "SYN-X08", "", "贷", "20", "", "CNY", "SYN-X15", "", "", SPLIT]
        source = book("two-columns.csv", [row], head=[*HEAD, "对方卡号"])
        waiting, count, total = {941, 942}, 35, "3044.00"
    else:
        # A receipt five days later can replace a receipt of 941, not of 942.
        row = ["2041-03-07 10:00:15", cells[0].account("B"), "合成乙", CARD, "", "贷",
               "300", "", "CNY", "SYN-X15", "", ""]
        source = book("receipt.csv", [row], head=["对方卡号" if h == "对方账号" else h for h in HEAD])
        waiting, count, total = {941}, 33, "2724.00"
    batch = register(client, cid, source)
    assert batch["rows"][2]["disposition"] == "imported"
    _round_trip(client, database, cid, cells, batch, waiting, count, {"CNY": total})


def test_pending_foreign_books_require_written_currency(client, database, make_case):
    cid = make_case()
    cells = _books(client, cid, "USD")
    _check(client, cid, cells, set(), 30, {"USD": "1824.00"})
    # A balance column can leave a pending journal fact even without a typed movement.
    # Only the last row of the three actually rules out USD.
    rows = [["2041-03-02 10:00:15", THIRD, "合成丙", cell.account("A"), "", direction,
             "20", "100", currency, f"SYN-X{cell.number}", "", "", status]
            for cell, (direction, status, currency) in zip(cells, [
                ("贷", "02", ""), ("未释义", "1", ""), ("未释义", "1", "CNY")], strict=True)]
    rows.append(["2041-04-30 11:00:01", THIRD, "合成丙", "SYN-O-20", "", "借", "7", "90", "CNY",
                 "SYN-OTHER", "转账", "", "1"])
    batch = register(client, cid, book("pending.csv", rows, head=[*HEAD, "交易是否成功"]))
    for n in (2, 3, 4):
        assert not batch["rows"][n]["flow_id"]
    _round_trip(client, database, cid, cells, batch, {941, 942}, 35, {"CNY": "7.00", "USD": "3024.00"},
                initial=(30, "USD", "1824.00"))
