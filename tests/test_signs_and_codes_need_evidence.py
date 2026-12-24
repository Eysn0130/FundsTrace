"""A sign or a bank's own number says nothing by itself (2026-12-24).

A card's bill writes a purchase as plus and a refund as minus; a statement of a
deposit writes them the other way. Which one a table is, its balances show, or
the bank's own class of the postings, the whole cell. Where neither does, a row
under a card's number is not counted and 2+1 is asked. A currency written as a
bank's own number (001) counts as CNY only where the table proves it. Every
expected payment below is written by hand; every table is synthetic.
"""
import json

import pytest

from app import table_import
from test_table_structure_reading import lines

CARD, SHOP = "6222000000001111", "合成商户"
BILL = ["入账日期", "卡号", "商户号", "商户名称", "交易类型", "交易金额"]
PLAIN = ["交易时间", "本方账号", "对方账号", "交易类型", "交易金额"]


def read(head, rows):
    """[(paid by or to the own account, amount, currency) or the reason a row waits, with what is asked]."""
    plan = table_import.parse(lines(head, *rows), suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    flows, found = iter(plan["rows"]), []
    for record in plan["records"]:
        flow = next(flows) if record["disposition"] == "accepted" else None
        asked = record["details"].get("amount_sign_question")
        asked = json.loads(asked)["field"] if asked else None
        own = rows[0][1]
        found.append((record["reason_code"], asked) if flow is None else
                     ("out" if flow["payer_account"] == own else "in", str(flow["amount"]), flow["currency"], asked))
    return found


def bill(*rows, head=BILL):
    return [[f"2024-01-{day:02d} 10:00:00", CARD, f"M{day}", SHOP, kind, *cells] for day, (kind, *cells) in enumerate(rows, 1)]


def plain(*rows):
    return [[f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", *cells] for day, cells in enumerate(rows, 1)]


def test_a_card_bill_without_flags_or_balances_reads_its_signs_by_the_class_of_its_postings():
    assert read(BILL, bill(("消费", "100.00"), ("消费", "50.00"), ("退货退税", "-20.00"), ("退货退税", "-5.00"))) == [
        ("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None), ("in", "20.00", "CNY", None), ("in", "5.00", "CNY", None)]
    # A class that goes either way follows the signs the others explain.
    assert read(BILL, bill(("消费", "100.00"), ("还款", "-50.00"), ("其他", "7.00"))) == [
        ("out", "100.00", "CNY", None), ("in", "50.00", "CNY", None), ("out", "7.00", "CNY", None)]
    assert read(BILL, bill(("POS消费", "100.00"), ("ATM取现", "50.00"))) == [("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None)]


def test_a_debit_card_writes_the_same_postings_the_other_way():
    assert read(BILL, bill(("消费", "-100.00"), ("还款", "-50.00"), ("退货", "20.00"))) == [
        ("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None), ("in", "20.00", "CNY", None)]


@pytest.mark.parametrize("kinds", [("", "", ""), ("其他", "还款", "转账"), ("消费类贷款", "还款", "消费撤销申请")])
def test_a_card_whose_postings_name_no_direction_is_asked(kinds):
    signs = ("100.00", "-50.00", "7.00")
    assert read(BILL, bill(*zip(kinds, signs))) == [
        ("missing_direction", "direction"), ("negative_amount", "direction"), ("missing_direction", "direction")]


def test_one_odd_row_never_takes_the_direction_from_the_table():
    usual = [("消费", f"{100 + day}.00") for day in range(20)]
    found = read(BILL, bill(*usual, ("消费", "-8.00"), ("退货", "-9.00")))
    assert found[:20] == [("out", amount, "CNY", None) for _, amount in usual]
    assert found[20:] == [("in", "8.00", "CNY", "direction"), ("in", "9.00", "CNY", None)]
    # Two readings of the signs with no usual one: none is taken.
    assert {row[0] for row in read(BILL, bill(("消费", "100.00"), ("消费", "-50.00")))} == {"missing_direction", "negative_amount"}


def test_an_account_heading_keeps_its_signs_unless_the_classes_deny_them():
    kept = [("in", "100.00", "CNY", None), ("out", "30.00", "CNY", None)]
    assert read(PLAIN, plain(("转账", "100.00"), ("转账", "-30.00"))) == kept
    assert read(PLAIN, plain(("转入", "100.00"), ("消费", "-30.00"))) == kept
    # A shop's sales or a card's purchases: nothing on the table says which.
    assert read(PLAIN, plain(("消费", "100.00"), ("退货", "-30.00"))) == [("missing_direction", "direction"), ("negative_amount", "direction")]


@pytest.mark.parametrize("signed", [True, False])
def test_a_card_whose_purchases_raise_the_balance_owes_it(signed):
    """No heading says 信用卡: 1000 owed, 100, 50 and 30 spent, 120 repaid, 10 spent."""
    rows = bill(("消费", "100.00", "1100.00"), ("消费", "50.00", "1150.00"), ("取现", "30.00", "1180.00"),
                ("还款", "-120.00" if signed else "120.00", "1060.00"), ("消费", "10.00", "1070.00"))
    paid = [("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None), ("out", "30.00", "CNY", None),
            ("in", "120.00", "CNY", None), ("out", "10.00", "CNY", None)]
    assert read([*BILL, "余额"], rows) == paid
    # One or two such rows turn no book, and it is not read as a deposit either.
    assert {row[1] for row in read([*BILL, "余额"], rows[:3])} == {"direction"}
    # Named a deposit, the balances stand, and the rows whose class denies them ask.
    raw = "\n".join(("账户类型：借记卡", ",".join([*BILL, "余额"]), *map(",".join, rows), "")).encode()
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    assert [flow["payee_account"] for flow in plan["rows"] if str(flow["amount"]) == "50.00"] == [CARD]


def test_a_card_whose_purchases_lower_the_balance_holds_it():
    rows = bill(("消费", "-100.00", "900.00"), ("消费", "-50.00", "850.00"), ("转入", "120.00", "970.00"), ("消费", "-10.00", "960.00"))
    assert read([*BILL, "余额"], rows) == [("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None),
                                         ("in", "120.00", "CNY", None), ("out", "10.00", "CNY", None)]


def test_what_people_write_in_a_remark_is_no_class_of_a_posting():
    head, kinds = [*BILL[:4], "备注", "交易金额"], ("消费", "消费", "退货退税")
    assert {row[0] for row in read(head, bill(*zip(kinds, ("100.00", "50.00", "-20.00"))))} == {"missing_direction", "negative_amount"}


COINS = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易货币", "余额", "币种名称"]


def coins(*rows):
    return [[f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", *cells] for day, cells in enumerate(rows, 1)]


def test_a_banks_own_currency_number_counts_only_where_the_table_proves_it():
    asked, paid = ("invalid_currency", "currency"), ("out", "5.00", "CNY", None)
    # The name stands beside it, on one row for all.
    assert read(COINS, coins(("出", "5.00", "001", "", "人民币"), ("出", "5.00", "001", "", ""))) == [paid, paid]
    # The balance runs on from a row in CNY.
    assert read(COINS[:-1], coins(("出", "5.00", "人民币", "90.00"), ("出", "5.00", "001", "85.00"))) == [paid, paid]
    # Nothing proves it, or something denies it.
    assert read(COINS[:-1], coins(("出", "5.00", "001", ""), ("出", "5.00", "001", ""))) == [asked, asked]
    assert read(COINS, coins(("出", "5.00", "001", "", "美元"), ("出", "5.00", "001", "", ""))) == [asked, asked]
    assert read(COINS, coins(("出", "5.00", "001", "", "人民币"), ("出", "5.00", "001", "", "美元"))) == [asked, asked]
    assert read(COINS[:-1], coins(("出", "5.00", "美元", "90.00"), ("出", "5.00", "001", "85.00")))[1] == asked
    # Two numbers are two currencies.
    assert read(COINS, coins(("出", "5.00", "001", "", "人民币"), ("出", "5.00", "014", "", ""))) == [asked, asked]


@pytest.mark.parametrize("word", ["元", "人民币户", "CNY钞", "156-人民币", "人民币(156)"])
def test_a_currency_cell_that_names_cny_in_other_words_is_cny(word):
    assert read(COINS[:-1], coins(("出", "5.00", word, ""))) == [("out", "5.00", "CNY", None)]


@pytest.mark.parametrize("word", ["未知", "外币", "人民币/美元", "日圆", "840"])
def test_a_currency_cell_that_names_none_or_another_is_asked(word):
    assert read(COINS[:-1], coins(("出", "5.00", word, ""))) == [("invalid_currency", "currency")]


def test_a_package_keeps_what_was_read_and_what_is_asked(client, make_case):
    from test_mirror_pending_groups import export_import
    from test_signed_amount_direction import _csv, _import, _money_flows, _records
    case_id = make_case("Synthetic card bill and codes")
    view, job = _import(client, case_id, "bill.csv", _csv(BILL, bill(("消费", "100.00"), ("消费", "50.00"), ("退货退税", "-20.00"))))
    assert job["result"]["ok"] == 3
    # The book is marked owed: no deposit's balance reads it.
    details = [item["details"] for row, item in _records(client, case_id, view).items() if row > 1]
    assert {(item["direction_basis"], item["source_book_kind"]) for item in details} == {("source_posting_kind_sign", "liability")}
    head, held = [*COINS[:-2], "交易类型"], coins(("出", "5.00", "001", "消费"), ("", "7.00", "CNY", "预授权冻结"))
    view, _ = _import(client, case_id, "codes.csv", _csv(head, held))
    asked = [(item["disposition"], item["reason_code"], json.loads(item["details"]["amount_sign_question"])["field"])
             for row, item in sorted(_records(client, case_id, view).items()) if row > 1]
    assert asked == [("unresolved", "invalid_currency", "currency"), ("non_transaction", "limit_change", "status")]
    assert _records(client, case_id, view)[3]["details"]["canonical_currency"] == "CNY"
    flows = _money_flows(client, case_id)
    assert {(payer == CARD, payee == CARD, amount) for payer, payee, amount in flows} == {
        (True, False, "100.00"), (True, False, "50.00"), (False, True, "20.00")}
    _, restored = export_import(client, case_id)
    assert _money_flows(client, restored) == flows


def test_a_debt_beside_a_deposit_speaks_for_its_own_signs_only():
    """Two cards in one table: 0011 owes and writes purchases as plus, 0022 holds money and writes them as minus."""
    debt = bill(("消费", "100.00", "1100.00"), ("消费", "50.00", "1150.00"), ("取现", "30.00", "1180.00"), ("消费", "20.00", "1200.00"),
                ("还款", "-120.00", "1080.00"))
    held = [[row[0], "6222000000000022", *row[2:]] for row in bill(
        ("消费", "-100.00", "900.00"), ("消费", "-50.00", "850.00"), ("转入", "70.00", "920.00"))]
    plan = table_import.parse(lines([*BILL, "余额"], *debt, *held), suffix=".csv", _structure_reading=True, _auto_event_profile=True,
                              _amount_sign=True)
    paid = [(str(flow["amount"]), "out" if flow["payer_account"] else "in", (flow["payer_account"] or flow["payee_account"])[-4:])
            for flow in plan["rows"]]
    assert paid == [("100.00", "out", "1111"), ("50.00", "out", "1111"), ("30.00", "out", "1111"), ("20.00", "out", "1111"),
                    ("120.00", "in", "1111"), ("100.00", "out", "0022"), ("50.00", "out", "0022"), ("70.00", "in", "0022")]
