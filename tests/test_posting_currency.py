"""One posting book per physical region, with the transaction retained separately."""
from decimal import Decimal

import pytest

from test_cross_source_support import cold_reopen
from test_flag_fx import _books
from test_flag_inverted_facts import HEADER, OWN, WAIT, _check, _rows
from test_import_balance_rule import OPEN_BALANCE, complete, frozen, ledger, preview
from test_signed_amount_direction import _csv, _import, _observations, _records


@pytest.mark.parametrize("extra", ["支出", "支出金额", "出账金额", "其他支出", "支出(分)"])
def test_a_spare_heading_cannot_turn_two_posting_books_into_one(client, make_case, extra):
    data, expected = _books("入账金额/分")
    header, *rows = data.decode().splitlines()
    content = ("\n".join([header + "," + extra, *(row + "," for row in rows)]) + "\n").encode()
    view, records = _check(client, make_case(), content, expected)
    assert view["table_summary"]["currency_totals"] == {"EUR": "11.00", "USD": "10.00"}
    assert all(r["details"]["direction_basis"] == "explicit_direction" for r in records.values())


@pytest.mark.parametrize("currency", ["入账币种代码", "记账币别代码", "帐户币别"])
def test_local_posting_unit_is_independent_of_the_transaction(client, make_case, database, currency):
    head = [*HEADER, "交易币种", "入账金额", "入账单位", currency]
    head[1] = "交易金额【分】"
    lines = [[f"2026-03-01 11:0{i}:00", "735", "收", "", OWN, "SYN-N", "CNY", "100", unit, "USD"]
             for i, unit in enumerate(("分", "元", "", "厘"))]
    _, records = _check(client, make_case(), _csv(head, lines), [
        ("SYN-N", OWN, "1.00", "USD"), ("SYN-N", OWN, "100.00", "USD"), "unknown_unit", "unknown_unit"],
        database=database)
    for n in (2, 3):
        details = records[n]["details"]
        assert (details["source_transaction_amount"], details["source_transaction_currency"]) == ("7.35", "CNY")


def test_each_book_balance_must_agree_with_the_posting_currency(client, make_case, database):
    head = [*HEADER, "交易币种", "入账金额(分)", "入账币种", "交易前账面余额", "交易前账面余额单位"]
    head[3] = "交易后账面余额【分】"
    rows = [
        ["2026-03-01 10:01:00", "7", "", "100100", OWN, "SYN-A", "CNY", "100", "USD", "1000", "人民币元"],
        ["2026-03-01 10:02:00", "7", "", "100100", OWN, "SYN-B", "USD", "100", "CNY", "1000", "人民币元"],
        ["2026-03-01 10:03:00", "7", "", "CNY 100200", OWN, "SYN-C", "CNY", "100", "USD", "1001", "元"],
    ]
    _, records = _check(client, make_case(), _csv(head, rows), [
        "currency_unit_conflict", ("SYN-B", OWN, "1.00", "CNY"), "currency_unit_conflict"], database=database)
    assert records[3]["details"]["direction_basis"] == "same_entry_book_balances"


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("matches", [True, False])
def test_the_inverted_segment_uses_only_its_book(client, make_case, matches, reverse):
    head = [*HEADER, "交易币种", "入账金额(分)", "入账币种"]
    head[3] = "交易余额(人民币元)"
    rows, expected = _rows(), []
    for i, row in enumerate(rows):
        amount, peer = row[1], row[5]
        row[1] = "7.00"
        row.extend(["USD" if matches else "CNY", str(int(Decimal(amount) * 100)), "CNY" if matches else "USD"])
        ends = (OWN, peer) if i % 3 == 2 else (peer, OWN)
        expected.append(((*ends, amount, "CNY") if i else WAIT) if matches else "currency_unit_conflict")
    if reverse:
        rows.reverse()
        expected.reverse()
    _check(client, make_case(), _csv(head, rows), expected)


@pytest.mark.parametrize("mode", ["same", "reverse", "separate", "other", "blank", "masked", "header", "reorder"])
def test_the_first_posting_has_no_predecessor_on_another_card_or_region(client, make_case, database, mode):
    header = [*HEADER, "交易卡号", "交易币种", "入账金额(分)", "入账币种"]
    one = ["2026-03-01 10:10:00", "2", "收", "100", OWN, "SYN-M", "SYN-C1", "USD", "1800", "HKD"]
    card = {"blank": "", "masked": "****", "other": "SYN-C2", "separate": "SYN-C2"}.get(mode, "SYN-C1")
    two = ["2026-03-01 10:11:00", "1", "", "92", OWN, "SYN-N", card, "USD", "800", "HKD"]
    rows = [one, two]
    expected = [("SYN-M", OWN, "18.00", "HKD")]
    if mode in {"same", "reverse"}:
        expected.append((OWN, "SYN-N", "8.00", "HKD"))
    if mode == "separate":
        rows.insert(0, ["2026-03-01 10:09:00", "2", "收", "84", OWN, "SYN-Z", card, "USD", "1400", "HKD"])
        expected += [("SYN-Z", OWN, "14.00", "HKD"), ("SYN-N", OWN, "8.00", "HKD")]
    if mode == "reverse":
        rows.reverse()
    if mode in {"header", "reorder"}:
        rows.insert(1, header.copy())
        if mode == "reorder":
            for row in rows[1:]:
                row[1], row[3] = row[3], row[1]
    case = make_case()
    view, job = _import(client, case, "book.csv", _csv(header, rows))
    assert job["result"]["ok"] == view["table_summary"]["accepted"] == len(expected)
    cold_reopen(database)
    assert sorted((r["payer_account"], r["payee_account"], r["amount"], r["currency"])
                  for r in _observations(client, case)) == sorted(expected)
    if len(expected) == 1:
        assert _records(client, case, view)[len(rows) + 1]["reason_code"] == "missing_direction"


@pytest.mark.parametrize("card,stamp,proved", [
    ("SYN-C2", "10:11:00", False), ("SYN-C1", "10:10:00.500", False), ("SYN-C1", "10:11:00", True)])
def test_a_subcent_amount_cannot_be_repaired_from_a_different_book_or_overlapping_clock(
        client, make_case, card, stamp, proved):
    rows = [["2026-03-01 10:10:00", "18", "收", "100", OWN, "SYN-M", "SYN-C1"],
            ["2026-03-01 " + stamp, "8.001", "付", "92", OWN, "SYN-N", card]]
    _check(client, make_case(), _csv([*HEADER, "交易卡号"], rows), [
        ("SYN-M", OWN, "18.00", "CNY"), (OWN, "SYN-N", "8.00", "CNY") if proved else "amount_precision"])


@pytest.mark.parametrize("heading,offset,reverse", [
    ("本笔余额/分", 0, False), ("本次余额/分", 100, True), ("本笔余额【分】", 100, False),
    ("核对值/分", 100, True), ("本笔余额分", 100, False)])
@pytest.mark.parametrize("one_cent", [False, True])
def test_all_physical_balances_compete_at_their_own_scale(client, make_case, heading, offset, reverse, one_cent):
    raw = ledger(OPEN_BALANCE + "," + heading, reverse=reverse,
                 extra=lambda i, a, side, b: [str(int((b + offset) * 100) + int(one_cent and i == 12))])
    case = make_case()
    view = preview(client, case, raw)
    assert frozen(view) == ([("balance", 6, "rule_verified", "rule")] if one_cent else [])
    assert complete(client, case, view, ready=True)["result"]["ok"] == 24
    balances = [r["balance"] for r in sorted(_observations(client, case), key=lambda row: row["trade_time"])]
    assert balances == ([line.split(",")[5] for line in ledger(OPEN_BALANCE).decode().splitlines()[1:]]
                        if one_cent else [None] * 24)
