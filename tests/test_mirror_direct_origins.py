"""A posted amount, a source currency and a card actually written on a row are distinct facts."""
import csv

import pytest

from test_cross_source_support import register, withdraw
from test_ledger_mirror_pairs import counted, listing, track_all
from test_mirror_closed_side import GAP_BEFORE, _cell, _render
from test_mirror_closed_side_rule import _reopen
from test_mirror_posted_card_claims import CARD, SPLIT, THIRD, _books, _check, _round_trip
from test_mirror_second_review import HEAD, book


@pytest.mark.parametrize("short,status,unit,card,waiting,count,amounts", [
    (False, "1", "CNY", CARD, {941, 942}, 37, {"CNY": "3071.00"}),
    (True, "1", "CNY", SPLIT, {941, 942}, 32, {"CNY": "1571.00"}),
    (True, "1", "CNY", CARD, {941, 942}, 31, {"CNY": "1564.00"}),
    (False, "02", "CNY", SPLIT, {941, 942}, 35, {"CNY": "3031.00"}),
    (False, "1", "USD", CARD, set(), 33, {"CNY": "1831.00", "USD": "40.00"}),
], ids=["run", "short", "short-direct", "pending", "foreign"])
def test_own_card_on_a_different_account(client, database, make_case, short, status, unit, card,
                                         waiting, count, amounts):
    cid = make_case()
    cells = _books(client, cid, "CNY", short=short)
    initial = (27, "CNY", "924.00") if short else (30, "CNY", "1824.00")
    _check(client, cid, cells, set(), initial[0], {"CNY": initial[2]})
    # A third book records two movements, net zero, on the contested card.
    # Two affected accounts regain one (short) or two (run) observations of 300 each.
    rows = [[f"2041-03-02 10:00:{sec}", THIRD, "合成丙", "SYN-X08", "合成丁", sign, "20", "",
             unit, f"SYN-X{sec}", "", "", status, card] for sec, sign in ((15, "贷"), (25, "借"))]
    if not short or card == SPLIT:
        # Retain the 7-yuan control used to commit the pending journal.
        # The original short-window case has just the two contested rows.
        rows.append(["2041-04-30 11:00:01", "SYN-O-10", "合成丙", "SYN-O-20", "", "借", "7", "",
                     "CNY", "SYN-OTHER", "转账", "", "1", ""])
    batch = register(client, cid, book("third.csv", rows, head=[*HEAD, "交易是否成功", "本方卡号"]))
    for n in (2, 3):
        assert bool(batch["rows"][n]["flow_id"]) == (status == "1")
    _round_trip(client, database, cid, cells, batch, waiting, count, amounts, initial=initial)


@pytest.mark.parametrize("source", ["blank", "absent", "explicit", "other_accounts"])
def test_two_possible_receipt_currencies(client, database, make_case, source):
    cid = make_case()
    # One run with only B closed, one 120-second pair. Each side has eight
    # bookends of 1 and three postings of 300. Keep both receipt books intact.
    cells = [_cell(820, [(0, 3), (45, 48)], extra=GAP_BEFORE), _cell(821, [(10, 13)], days=1)]
    files = _render(cells)
    receipts = files["B-closed-side.csv"]
    register(client, cid, ("receipts.csv", receipts))
    header, *original = csv.reader(receipts.decode().splitlines())
    dollars = [r.copy() for r in original]
    for row in dollars:
        row[8], row[9] = "USD", row[9].replace("SYN-00", "USD-00")
        if source == "other_accounts":
            for position in (1, 3):
                row[position] = row[position].replace("SYN-00", "USD-00")
    # The account numbers have the same prefix as the serial. A global
    # replacement produces a different ledger, not another receipt.
    for position in (1, 3):
        cny = {r[position] for r in original if r[position]}
        usd = {r[position] for r in dollars if r[position]}
        assert cny and usd
        assert cny.isdisjoint(usd) if source == "other_accounts" else cny == usd
    register(client, cid, book("dollars.csv", dollars, head=header))
    head, *rows = csv.reader(files["A-closed-side.csv"].decode().splitlines())
    if source == "absent":
        for row in [head, *rows]:
            row.pop(8)
    elif source != "explicit":
        for row in rows:
            row[8] = ""
    batch = register(client, cid, book("payments.csv", rows, head=head))
    track_all(client, cid)
    for cold in (False, True):
        if cold:
            _reopen(database)
        if source in ("explicit", "other_accounts"):
            _check(client, cid, cells, set(), 30, {"CNY": "916.00", "USD": "908.00"})
        else:
            _check(client, cid, cells, {820, 821}, 33, {"CNY": "1816.00", "USD": "908.00"})
    assert withdraw(client, cid, batch) == 200
    assert counted(client, cid) == (22, [{"currency": c, "amount": "908.00"} for c in ("CNY", "USD")], 0)


def test_a_card_claim_is_not_every_row_of_another_holder(client, database, make_case):
    cid = make_case()
    cells = _books(client, cid, "CNY")
    head = [*HEAD, "交易是否成功", "本方卡号"]
    # A late declaration by the third holder is genuine. Neither intervening
    # row uses the card, regardless of whether it has been posted yet.
    rows = [[f"2041-03-02 10:00:{sec}", THIRD, "合成丙", "SYN-X08", "", "借", "20", "",
             "CNY", f"SYN-X{sec}", "", "", status, ""] for sec, status in ((15, "1"), (25, "02"))]
    rows.append(["2041-04-30 11:00:01", THIRD, "合成丙", "SYN-X08", "", "借", "7", "",
                 "CNY", "SYN-OTHER", "", "", "1", CARD])
    batch = register(client, cid, book("other.csv", rows, head=head))
    assert batch["rows"][3]["reason_code"] == "unknown_status"
    _check(client, cid, cells, set(), 32, {"CNY": "1851.00"})
    # Five days later only the wider rival search can see the card. The
    # matching payee identifies just one of the two exposed relations.
    rival = ["2041-03-07 10:00:12", THIRD, "合成丙", cells[0].account("B"), "", "借", "300", "",
             "CNY", "SYN-X12", "", "", "1", SPLIT]
    extra = register(client, cid, book("wide.csv", [rival], head=head))
    _round_trip(client, database, cid, cells, extra, {941}, 35, {"CNY": "2751.00"},
                initial=(32, "CNY", "1851.00"))


@pytest.mark.parametrize("status", ["1", "02"])
def test_named_three_day_pair_and_unverified_receipt(client, database, make_case, status):
    from test_mirror_pending_groups import decide
    from test_mirror_second_review import A, B, gap_books

    cid = make_case()
    for name, body in gap_books("", "", "SYN-NAMED-001", "SYN-NAMED-001"):
        head, *rows = csv.reader(body.decode().splitlines())
        if name == "b.csv":
            rows[1][8] = ""
        register(client, cid, book(name, rows, head=head))
    ids = track_all(client, cid)
    assert len(ids) == 6
    assert counted(client, cid) == (5, [{"currency": "CNY", "amount": "104.00"}], 1)
    # The receipt's source is blank. A second possible payment is on the
    # third calendar day, outside the interval between the named pair.
    rows = [["2041-01-07 08:00:10", A, "合成甲", B, "合成乙", "借", "100", "", "USD",
             "SYN-USD", "", "", status],
            ["2041-02-10 08:00:10", THIRD, "合成丙", "SYN-X08", "", "借", "7", "", "CNY",
             "SYN-OTHER", "", "", "1"]]
    batch = register(client, cid, book("dollars.csv", rows, head=[*HEAD, "交易是否成功"]))
    assert bool(batch["rows"][2]["flow_id"]) == (status == "1")
    totals = [{"currency": "CNY", "amount": "211.00"}]
    if status == "1":
        totals.append({"currency": "USD", "amount": "100.00"})
    _reopen(database)
    assert counted(client, cid) == (7 + (status == "1"), totals, 0)
    [group] = client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()["mirror_pending"]
    pair = [item for item in listing(client, cid)["items"] if item["trade_no"] == "SYN-NAMED-001"]
    assert set(group["member_ids"]) == {row["id"] for row in pair}
    assert all(row["mirror_peer_id"] is None for row in pair)
    # A manual separation survives removal of the currency rival.
    assert decide(client, cid, group, "separate").status_code == 200
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert counted(client, cid) == (6, [{"currency": "CNY", "amount": "204.00"}], 0)
    assert not client.get("/api/graph", params={"case_id": cid}).raise_for_status().json()["mirror_pending"]


def test_foreign_alternatives_follow_the_written_window_and_endpoints(client, database, make_case):
    cid = make_case()
    # The first debit alone lacks a currency. A different debit in the
    # very same source explicitly says CNY. The scan starts at 10:00:35.
    cases = [
        ("2041-02-20 10:00", "贷", "A", "300"),
        ("2041-02-20 10:00:34", "贷", "A", "300"),
        ("2041-03-07 10:00:12", "借", "A", "300"),
        ("2041-03-07 10:00:12", "贷", "Z", "300"),
        ("2041-03-07 10:00:12", "贷", "A", "299.99"),
    ]
    cells = [_cell(n, [(35, 38), (80, 83)], extra=GAP_BEFORE) for n in range(830, 835)]
    for name, data in _render(cells).items():
        head, *rows = csv.reader(data.decode().splitlines())
        for row in rows:
            if row[9].endswith("-P0"):
                row[8] = ""
        register(client, cid, book(name, rows, head=head))
    track_all(client, cid)
    _check(client, cid, cells, set(), 50, {"CNY": "3040.00"})
    rivals = [[stamp, cell.account("B"), "合成乙", cell.account(other), "", sign, amount, "", "USD",
               f"SYN-X{cell.number}", "", ""] for cell, (stamp, sign, other, amount) in zip(cells, cases, strict=True)]
    batch = register(client, cid, book("alternatives.csv", rivals))
    assert all(r["flow_id"] for r in batch["rows"].values())
    # Only the first possible receipt contests closure. Two 300s return.
    _round_trip(client, database, cid, cells, batch, {830}, 57, {"CNY": "3640.00", "USD": "1499.99"},
                initial=(50, "CNY", "3040.00"))
