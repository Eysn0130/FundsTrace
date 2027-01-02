"""A sign or a bank's own number says nothing by itself (2026-12-24).

A card's bill writes a purchase as plus and a refund as minus; a statement of a
deposit writes them the other way. Which one a table is, its balances show, or
the bank's own class of the postings, the whole cell. Where neither does, a row
under a card's number is not counted and 2+1 is asked. A currency written as a
bank's own number (001) counts as CNY only where the table proves it; elsewhere
the row counts with its currency open as written, and is asked once for each
writing (coordinator's ruling of 2026-12-24, 15:41Z and later: a row whose amount
and way are proved is never left out for its currency). Every
expected payment below is written by hand; every table is synthetic.
"""
from decimal import Decimal
from hashlib import sha256
import io
import json

import pytest

from app import owed_tables, table_import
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
        own = next(row[1] for row in rows if row[1])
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
    # Without a sign, a flag or a balance a purchase alone states no direction (ruling of 2026-12-29); cash drawn does.
    assert read(BILL, bill(("POS消费", "100.00"), ("ATM取现", "50.00"))) == [("missing_direction", "direction"), ("out", "50.00", "CNY", None)]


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
    # 转账 goes either way: nothing shows what the minus means, and the table asks once.
    assert read(PLAIN, plain(("转账", "100.00"), ("转账", "-30.00"))) == [(*kept[0][:3], "direction"), kept[1]]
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
    # Named a deposit, its classes and its title deny each other: nothing is read, and one question stands for the table.
    raw = "\n".join(("账户类型：借记卡", ",".join([*BILL, "余额"]), *map(",".join, rows), "")).encode()
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    asked = {json.loads(item["details"]["amount_sign_question"])["reason"] for item in plan["records"] if item["source_row"] > 2}
    assert not plan["rows"] and asked == {owed_tables.REASONS[owed_tables.WAITS[owed_tables.CARD]]}


@pytest.mark.parametrize("signed", [True, False])
def test_only_a_repayment_among_the_classes_tells_a_debt_from_a_shops_sales(signed):
    """Sales raise a shop's balance and its refunds lower it, as purchases and refunds move a card's debt."""
    def table(back, head=BILL):
        left, rows = 1000, []
        for row, (kind, moved) in zip(bill(*[("",)] * 7), (("消费", 100), ("消费", 51), (back, -32), ("消费", 43), ("消费", 24), (back, -15), ("消费", 31))):
            left += moved
            rows.append([*row[:4], kind, f"{moved if signed else abs(moved)}.00", f"{left}.00"])
        return read([*head, "余额"], rows)
    ways = [row[0] for row in table("还款")]
    assert ways == ["out", "out", "in", "out", "out", "in", "out"]
    for found in (table("退货"), table("还款", [*BILL[:4], "摘要", BILL[5]])):
        assert {row[1] for row in found} == {"direction"} and {len(row) for row in found} == {2}


def test_a_card_whose_purchases_lower_the_balance_holds_it():
    rows = bill(("消费", "-100.00", "900.00"), ("消费", "-50.00", "850.00"), ("转入", "120.00", "970.00"), ("消费", "-10.00", "960.00"))
    assert read([*BILL, "余额"], rows) == [("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None),
                                         ("in", "120.00", "CNY", None), ("out", "10.00", "CNY", None)]


def running(start, *moves, signed=False, own="SYN-OWN"):
    """Rows of a deposit whose balances close: (class, movement), the amount with its sign or without one."""
    rows = []
    for day, (kind, moved) in enumerate(moves, 1):
        start += moved
        rows.append([f"2024-01-{day:02d} 10:00:00", own, "SYN-PEER", kind, f"{moved if signed else abs(moved)}.00", f"{start}.00"])
    return rows


SHOP_DAY = (("收款", 200), ("转账", 30), ("退款", -20), ("转账", -20), ("退款", -20), ("退款", -10), ("转账", 40), ("转账", -3))


@pytest.mark.parametrize("signed", [True, False])
@pytest.mark.parametrize("blank", [None, 0, 3, 6, 7])
def test_a_class_never_overrules_the_balances_of_an_account(signed, blank):
    """A shop's refund is paid. One row without its own account leaves every other row's direction as it was."""
    rows = running(1000, *SHOP_DAY, signed=signed)
    if blank is not None:
        rows[blank][1] = ""
    plan = table_import.parse(lines([*PLAIN, "余额"], *rows), suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    flows, ways = iter(plan["rows"]), []
    for record in plan["records"]:
        flow = next(flows) if record["disposition"] == "accepted" else None
        ways.append(None if flow is None else 1 if flow["payee_account"] == "SYN-OWN" else -1)
    waits = {place for place, way in enumerate(ways) if way is None}
    assert all(way in {None, 1 if moved > 0 else -1} for way, (_, moved) in zip(ways, SHOP_DAY))
    # Unsigned, a row with no balance read before it waits: the first, and the one below the blank.
    assert waits <= {place for place in (blank, *(() if signed else (0, (blank or 0) + 1))) if place is not None}


def test_refunds_alone_that_lower_the_balance_are_paid_and_the_first_waits():
    assert read([*PLAIN, "余额"], running(1000, ("退款", -20), ("退款", -30), ("退款", -15))) == [
        ("missing_direction", "direction"), ("out", "30.00", "CNY", "direction"), ("out", "15.00", "CNY", "direction")]


def test_a_cards_number_beside_the_account_changes_nothing():
    head = [*PLAIN[:2], "本方卡号", *PLAIN[2:]]
    rows = [[row[0], row[1], "", *row[2:]] for row in plain(*(("转账", f"{'-' * (day % 2)}{day}.00") for day in range(1, 13)))]
    expected = [("out" if day % 2 else "in", f"{day}.00", "CNY", None if day > 1 else "direction") for day in range(1, 13)]
    assert read(head, rows) == expected
    rows[3][2] = CARD
    assert read(head, rows) == expected
    # A shop's sales raise its balance: no card's debt, with or without the number.
    sales = running(1000, ("消费", 100), ("消费", 50), ("消费", 30), ("消费", 20), ("转账", -120))
    without = read([*PLAIN, "余额"], sales)
    assert [row[0] for row in without] == ["missing_direction", "in", "in", "in", "out"]
    assert read([*head, "余额"], [[*row[:2], CARD, *row[2:]] for row in sales]) == without


@pytest.mark.parametrize("place,kind", [(51, "退款"), (50, "消费")])
def test_one_class_never_withholds_a_table_of_an_account(place, kind):
    rows = [("转账", f"{'-' * (n % 2)}{n + 1}.00") for n in range(200)]
    expected = [("out" if n % 2 else "in", f"{n + 1}.00", "CNY", None if n else "direction") for n in range(200)]
    def table(rows):
        return [[f"2024-01-{1 + n // 24:02d} {n % 24:02d}:00:00", "SYN-OWN", "SYN-PEER", *cells] for n, cells in enumerate(rows)]
    assert read(PLAIN, table(rows)) == expected
    rows[place] = kind, rows[place][1]
    expected[place] = *expected[place][:3], "direction"
    assert read(PLAIN, table(rows)) == expected


def test_signs_that_every_balance_denies_are_read_by_the_balances_and_asked_once():
    """Payments written as plus and receipts as minus: every balance but the first row's shows it, and that row asks."""
    head, rows = [*PLAIN[:3], "交易金额", "余额"], []
    balance = 1000
    for day, paid in enumerate((50, 100, -70, 30, -20, 40), 1):
        balance -= paid
        rows.append([f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", f"{paid}.00", f"{balance}.00"])
    assert read(head, rows) == [("out", "50.00", "CNY", "direction"), ("out", "100.00", "CNY", None), ("in", "70.00", "CNY", None),
                                ("out", "30.00", "CNY", None), ("in", "20.00", "CNY", None), ("out", "40.00", "CNY", None)]


BOOK = [("付款", -264), ("转账", 207), ("转账", 181), ("转账", 98), ("转账", -50), ("转账", 70), ("转账", -20), ("转账", 33), ("转账", -44),
        ("转账", 55), ("付款", -5), ("转账", 60)]


def turned(moves):
    """A deposit that writes what it pays as plus and what it receives as minus."""
    return [[*row[:4], f"{-moved}.00", row[5]] for row, (_, moved) in zip(running(5000, *moves), moves)]


def right(found, moves):
    """No row is read against the way its money went; the rows that wait."""
    assert all(row[0] in {"in" if moved > 0 else "out", "missing_direction", "negative_amount", "missing_identity"}
               for row, (_, moved) in zip(found, moves))
    return [place for place, row in enumerate(found) if row[0] not in {"in", "out"}]


def test_a_blank_account_turns_no_other_row_of_a_book_that_writes_payments_as_plus():
    head = [*PLAIN, "余额"]
    assert right(read(head, turned(BOOK)), BOOK) == []
    for blank in range(1, len(BOOK)):
        rows = turned(BOOK)
        rows[blank][1] = ""
        assert right(read(head, rows), BOOK) == [blank]


@pytest.mark.parametrize("moves", [
    [("付款", -92), ("转账", -47), ("收款", 171), ("工资", 51)],
    [("转账", -92), ("转账", -47), ("转账", 171), ("转账", 51), ("转账", -30)]])
@pytest.mark.parametrize("place", [1, 5])
def test_a_blank_account_or_balance_turns_no_row_of_a_short_book_either(moves, place):
    """Two balances are enough to say that a plus may be paid here: the rows they do not reach wait."""
    head = [*PLAIN, "余额"]
    assert right(read(head, turned(moves)), moves) == []
    for blank in range(len(moves)):
        rows = turned(moves)
        rows[blank][place] = ""
        waits = right(read(head, rows), moves)
        assert place == 5 or blank in waits


@pytest.mark.parametrize("own", ["SYN-OWN", CARD])
def test_two_balances_against_their_minus_count_and_ask(own):
    head = [PLAIN[0], "本方卡号" if own == CARD else "本方账号", *PLAIN[2:], "余额"]
    rows = [[f"2024-01-0{day} 10:00:00", own, "SYN-PEER", "转账", amount, balance]
            for day, (amount, balance) in enumerate((("-10.00", "4610.00"), ("-29.00", "4639.00"), ("-210.00", "4849.00")), 1)]
    assert read(head, rows) == [("negative_amount", "direction"), ("in", "29.00", "CNY", "direction"), ("in", "210.00", "CNY", "direction")]


def test_one_balance_never_overrules_every_class_of_a_card():
    head = [PLAIN[0], "本方卡号", *PLAIN[2:], "余额"]
    rows = [[f"2024-01-0{day} 10:00:00", CARD, "SYN-PEER", *cells] for day, cells in enumerate((
        ("取现", "297.00", "5297.00"), ("转账", "-54.00", "5243.00"), ("付款", "233.00", ""), ("消费", "100.00", "")), 1)]
    found = read(head, rows)
    assert [row[0] for row in found] == ["missing_direction", "out", "missing_direction", "missing_direction"]
    assert {row[-1] for row in found} == {"direction"}


@pytest.mark.parametrize("heading,word", [("摘要", "冲正"), ("是否冲正", "是")])
@pytest.mark.parametrize("amount,balance,way", [("-40.00", "1058.00", "in"), ("40.00", "978.00", "out")])
def test_a_reversal_moves_as_its_balance_says_and_teaches_the_signs_nothing(heading, word, amount, balance, way):
    """Twelve rows prove that a minus is paid. The reversal's original is not in the table."""
    moves = [("转账", (1 if step % 3 else -1) * step) for step in range(1, 13)]
    rows = [[*row, ""] for row in running(992, *moves, signed=True)]
    assert rows[-1][5] == "1010.00"
    rows.append(["2024-01-13 10:00:00", "SYN-OWN", "SYN-PEER", "转账", "8.00", "1018.00", ""])
    rows.append(["2024-01-14 10:00:00", "SYN-OWN", "SYN-PEER", "转账", amount, balance, word])
    found = read([*PLAIN, "余额", heading], rows)
    assert [row[0] for row in found] == [*("in" if moved > 0 else "out" for _, moved in moves), "in", way]
    # An ordinary row like it counts by its sign, and asks.
    rows[-1][6] = ""
    assert read([*PLAIN, "余额", heading], rows)[-1] == ("out" if way == "in" else "in", "40.00", "CNY", "direction")


def test_a_column_of_payments_keeps_its_name_where_refunds_outnumber_them():
    head = [*SPLIT[:5], "摘要"]
    rows = [[*row[:3], *cells] for row, cells in zip(plain((), (), (), ()), (
        ("", "5.00", ""), ("", "-7.00", "退款"), ("", "-8.00", "退款"), ("9.00", "", "")))]
    assert read(head, rows) == [("out", "5.00", "CNY", "direction"), ("in", "7.00", "CNY", None), ("in", "8.00", "CNY", None),
                                ("in", "9.00", "CNY", None)]
    # A column that writes every payment with a minus: the minus is notation.
    assert [row[0] for row in read(head, rows[1:])] == ["out", "out", "in"]


def test_a_question_about_the_signs_stands_on_a_row_that_counts():
    rows = turned(BOOK[1:4] + BOOK[5:10])
    rows[0][1] = ""
    found = read([*PLAIN, "余额"], rows)
    assert found[0][0] == "missing_identity" and [place for place, row in enumerate(found) if row[-1] == "direction"] == [1]


def test_an_account_cell_that_states_none_breaks_the_chain_of_balances():
    """The row between moved -10 of an account it does not name: the 5.00 after it moved up, not down."""
    rows = running(5000, ("存入", 20), ("转账", 20), ("退款", 20), ("付款", -10), ("退款", 5), ("利息", 20))
    rows[3][1] = "无"
    assert "out" not in {row[0] for row in read([*PLAIN, "余额"], rows)}


def test_a_balance_that_denies_a_minus_is_never_read_against_it():
    head, few = [*PLAIN, "余额"], BOOK[:4]
    rows = turned(few)
    rows[0][5] = ""
    # Two rows alone are proved: they count by their balances, and the two beside them wait.
    assert right(read(head, rows), few) == [0, 1]
    # The classes lean to the other reading: the balances stand, and those rows ask.
    odd = [("转账", 216), ("转账", -259), ("消费", 121), ("消费", 250), ("退款", -20), ("转账", 91)]
    found = read(head, turned(odd))
    assert right(found, odd) == [0]
    # The balance alone gives the second row its way and nothing says that it is money held, so the first that counts asks as well.
    assert [row[-1] for row in found] == ["direction", "direction", "direction", "direction", "direction", None]
    raw = "储蓄存款账户,,,,,\n".encode() + lines(head, *turned(odd))
    named = table_import.parse(raw, suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)["records"]
    assert [item["source_row"] for item in named if item["disposition"] == "accepted" and "amount_sign_question" not in item["details"]] == [4, 8]


def test_one_odd_class_never_turns_a_card_whose_other_rows_all_owe():
    spent = [("消费", 100), ("消费", 352), ("还款", -365), ("消费", 287), ("退款", -25), ("取现", 82), ("消费", 153), ("消费", 85), ("还款", -64),
             ("消费", 80), ("消费", 112), ("消费", 349), ("取现", 197), ("还款", -269), *(("消费", 10 * step) for step in range(3, 13))]
    rows = running(5000, *spent, own=CARD)
    expected = [("out" if moved > 0 else "in", f"{abs(moved)}.00", "CNY", None) for _, moved in spent]
    head = [PLAIN[0], "本方卡号", *PLAIN[2:], "余额"]
    assert read(head, rows) == expected
    rows[11][3] = "收款"
    expected[11] = *expected[11][:3], "direction"
    assert read(head, rows) == expected


SPLIT = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "是否冲正"]


@pytest.mark.parametrize("amount,way", [("7.00", "out"), ("-7.00", "in")])
def test_a_reversal_without_its_original_counts_and_withholds_no_other_row(amount, way):
    """The column gives the direction, and a minus turns it. With its original neither counts."""
    def table(first):
        return [[*row[:3], *cells] for row, cells in zip(plain((), (), ()), (("", first, "否"), ("", amount, "是"), ("9.00", "", "否")))]
    assert read(SPLIT, table("5.00")) == [("out", "5.00", "CNY", None), (way, "7.00", "CNY", None), ("in", "9.00", "CNY", None)]
    assert read(SPLIT, table("7.00")) == [("reversal_pair", None), ("reversal_pair", None), ("in", "9.00", "CNY", None)]
    plan = table_import.parse(lines(SPLIT, *table("5.00")), suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    assert [record["details"].get("reversal_note") for record in plan["records"]] == [None, "冲正行，原交易未定", None]


@pytest.mark.parametrize("amount,way", [("7.00", "in"), ("-7.00", "out")])
def test_a_reversal_whose_sign_alone_gives_its_direction_counts_by_it(amount, way):
    head = [*PLAIN[:3], "交易金额", "是否冲正"]
    assert read(head, plain(("-5.00", "否"), (amount, "是"), ("9.00", "否"))) == [
        ("out", "5.00", "CNY", "direction"), (way, "7.00", "CNY", None), ("in", "9.00", "CNY", None)]


def test_a_card_that_owes_is_no_deposit_where_one_row_names_no_card():
    rows = bill(("消费", "100.00", "1100.00"), ("消费", "50.00", "1150.00"), ("取现", "30.00", "1180.00"), ("消费", "20.00", "1200.00"),
                ("还款", "120.00", "1080.00"), ("消费", "5.00", "1085.00"))
    rows[-1][1] = ""
    assert read([*BILL, "余额"], rows) == [("out", "100.00", "CNY", None), ("out", "50.00", "CNY", None), ("out", "30.00", "CNY", None),
                                         ("out", "20.00", "CNY", None), ("missing_direction", "direction"), ("missing_identity", None)]


def test_what_people_write_in_a_remark_is_no_class_of_a_posting():
    head, kinds = [*BILL[:4], "备注", "交易金额"], ("消费", "消费", "退货退税")
    assert {row[0] for row in read(head, bill(*zip(kinds, ("100.00", "50.00", "-20.00"))))} == {"missing_direction", "negative_amount"}


COINS = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易货币", "余额", "币种名称"]


def coins(*rows):
    return [[f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", *cells] for day, cells in enumerate(rows, 1)]


def test_a_banks_own_currency_number_counts_only_where_the_table_proves_it():
    paid = ("out", "5.00", "CNY", None)
    asked, again = ("out", "5.00", "001", "currency"), ("out", "5.00", "001", None)
    dollars = ("out", "5.00", "USD", None)
    # The name stands beside it, on one row for all.
    assert read(COINS, coins(("出", "5.00", "001", "", "人民币"), ("出", "5.00", "001", "", ""))) == [paid, paid]
    # The balance runs on from a row in CNY.
    assert read(COINS[:-1], coins(("出", "5.00", "人民币", "90.00"), ("出", "5.00", "001", "85.00"))) == [paid, paid]
    # Nothing proves it, or something denies it.
    assert read(COINS[:-1], coins(("出", "5.00", "001", ""), ("出", "5.00", "001", ""))) == [asked, again]
    assert read(COINS, coins(("出", "5.00", "001", "", "美元"), ("出", "5.00", "001", "", ""))) == [dollars, asked]
    assert read(COINS, coins(("出", "5.00", "001", "", "人民币"), ("出", "5.00", "001", "", "美元"))) == [paid, dollars]
    assert read(COINS[:-1], coins(("出", "5.00", "美元", "90.00"), ("出", "5.00", "001", "85.00")))[1] == asked
    # Two numbers are two currencies.
    assert read(COINS, coins(("出", "5.00", "001", "", "人民币"), ("出", "5.00", "014", "", ""))) == [paid, ("out", "5.00", "014", "currency")]


@pytest.mark.parametrize("word", ["元", "人民币户", "CNY钞", "156-人民币", "人民币(156)"])
def test_a_currency_cell_that_names_cny_in_other_words_is_cny(word):
    assert read(COINS[:-1], coins(("出", "5.00", word, ""))) == [("out", "5.00", "CNY", None)]


@pytest.mark.parametrize("word", ["未知", "外币", "人民币/美元", "13"])
def test_a_currency_cell_that_names_none_or_another_counts_open_and_is_asked(word):
    assert read(COINS[:-1], coins(("出", "5.00", word, ""))) == [("out", "5.00", word, "currency")]


def test_a_currency_cell_with_the_number_of_a_currency_is_that_currency():
    assert read(COINS[:-1], coins(("出", "5.00", "840", ""))) == [("out", "5.00", "USD", None)]


@pytest.mark.parametrize("word", ["人民币万元", "人民币千元", "人民币亿元", "人民币分", "人民币角", "CNY万",
                                  "万元", "人民币 千", "人民币，万元"])
def test_a_currency_cell_that_states_a_unit_waits_and_is_asked(word):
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
    assert asked == [("imported", "transaction_valid", "currency"), ("non_transaction", "limit_change", "status")]
    assert _records(client, case_id, view)[3]["details"]["canonical_currency"] == "CNY"
    flows = _money_flows(client, case_id)
    assert {(payer == CARD, payee == CARD, amount) for payer, payee, amount in flows} == {
        (True, False, "100.00"), (True, False, "50.00"), (False, True, "20.00"),
        (False, False, "5.00")}  # Of another account, its currency open.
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


FLAGGED = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]


@pytest.mark.parametrize("word,way", [
    ("0-借", "out"), ("1-贷", "in"), ("01:贷", "in"), ("01：贷", "in"), ("D借", "out"), ("贷-1", "in"), ("0 借", "out"), ("1.贷", "in"),
    ("0/借", "out"), ("CR贷", "in"), ("1-收入", "in"), ("1-D", "out")])
def test_a_flag_that_writes_its_code_beside_its_word_says_what_the_word_says(word, way):
    assert read(FLAGGED, plain((word, "5.00"))) == [(way, "5.00", "CNY", None)]


@pytest.mark.parametrize("word,way", [("C借", "out"), ("C-借", "out"), ("D-贷", "in"), ("D贷", "in"), ("D-收入", "in"), ("C-支出", "out")])
def test_a_flag_whose_letter_and_word_part_counts_by_its_word_and_asks(word, way):
    """Ruling of 2026-12-24: the balance tells, and where none does the word stands with a question."""
    assert read(FLAGGED, plain((word, "5.00"))) == [(way, "5.00", "CNY", "direction")]


@pytest.mark.parametrize("word", ["1D", "A1", "2-冲正", "借贷", "0-", "1-其他", "A/C", "N/C", "B/D", "0--", "0:-"])
def test_a_code_beside_no_word_or_another_one_is_no_flag(word):
    assert read(FLAGGED, plain((word, "5.00")))[0][0] == "invalid_direction"


def moved(*moves, codes=("0", "1"), day="", up=False, own="SYN-OWN", start=1000):
    """Rows whose balances close, received as the first code and paid as the second."""
    rows = []
    for place, move in enumerate(moves, 1):
        start += move
        rows.append([day or f"2024-01-{place:02d} 10:00:00", own, "SYN-PEER", codes[move < 0], f"{abs(move)}.00", f"{start}.00"])
    return rows[::-1] if up else rows


@pytest.mark.parametrize("codes", [("1", "0"), ("3", "4")])
@pytest.mark.parametrize("up", [False, True])
@pytest.mark.parametrize("day", ["", "2024-01-01", "2024-01-01 10:00:00"])
@pytest.mark.parametrize("moves", [(5, -3, -7, 9), (5, 5, -5, -5), (5, -5, 5, -5), (-5, 8, -7)])
def test_a_few_rows_whose_balances_close_tell_what_two_codes_mean(codes, moves, day, up):
    """Equal amounts in one moment close down the page and up it: the codes keep one meaning in one order only. A page
    of one day, or of equal sums in turn, closes the other way round too where each balance stands before its payment:
    then 1 and 0 ask once as well (ruling of 2026-12-29), and nothing where only one order closes. Codes nobody has read
    ask once and count, about the order or whether the balance is money held."""
    one_way = not day and moves != (5, -5, 5, -5)
    open_ = codes != ("1", "0") or not one_way
    expected = [("in" if move > 0 else "out", f"{abs(move)}.00", "CNY", None) for move in moves]
    found = read([*FLAGGED, "余额"], moved(*moves, codes=codes, day=day, up=up))
    assert [(*row[:3], None) for row in found] == (expected[::-1] if up else expected)
    assert sum(row[3] is not None for row in found) == open_


@pytest.mark.parametrize("codes", [("0", "1"), ("1", "2"), ("3", "4")])
def test_what_a_code_means_only_the_balance_says(codes):
    """0 where the balance rises and 1 where it falls, or codes nobody has read: other codes, or a balance that is money
    owed. The rows count by the balance; the table asks once unless it shows that the balance is money held."""
    rows = moved(8000, -120, -300, -45, 950, codes=codes)
    ways = [("in" if move > 0 else "out") for move in (8000, -120, -300, -45, 950)]
    plain = read([*FLAGGED, "余额"], rows)
    held = read([*FLAGGED, "余额", "摘要"], [[*row, text] for row, text in zip(rows, ("工资", "餐饮消费", "超市消费", "交通", "转账"))])
    assert [row[0] for row in plain] == ways == [row[0] for row in held]
    assert sum(row[3] is not None for row in plain) == 1 and not any(row[3] for row in held)


def test_two_codes_keep_their_meaning_where_the_days_run_up_the_page_and_a_day_runs_down():
    rows = [["2024-01-04", "1", "1000.00"], ["2024-01-04", "1", "1005.00"], ["2024-01-03", "1", "995.00"], ["2024-01-02", "0", "995.00"],
            ["2024-01-02", "0", "990.00"]]
    found = read([*FLAGGED, "余额"], [[day, "SYN-OWN", "SYN-PEER", code, "5.00", balance] for day, code, balance in rows])
    assert all(row[0] in {way, "missing_direction"} for row, way in zip(found, ("in", "in", "in", "out", "out")))


@pytest.mark.parametrize("out,into,coin", [("0-借", "1-贷", "CNY"), ("D借", "C贷", "CNY"), ("借/付", "贷/收", "CNY"), ("借", "贷", "人民币户")])
def test_a_file_with_such_flags_is_booked_and_kept_by_its_package(client, make_case, out, into, coin):
    from test_mirror_pending_groups import export_import
    from test_signed_amount_direction import _csv, _import, _money_flows
    case_id = make_case("Synthetic coded flags")
    head = [*FLAGGED, "币种", "交易流水号", "余额"]
    rows = plain((out, "5.00", coin, "SYN-1", "95.00"), (into, "7.00", coin, "SYN-2", "102.00"))
    _, job = _import(client, case_id, "flags.csv", _csv(head, rows))
    assert job["result"]["ok"] == 2
    flows = _money_flows(client, case_id)
    assert {(payer == "SYN-OWN", payee == "SYN-OWN", amount) for payer, payee, amount in flows} == {(True, False, "5.00"), (False, True, "7.00")}
    assert _money_flows(client, export_import(client, case_id)[1]) == flows


CODED = [*FLAGGED, "币种", "余额", "摘要", "交易状态"]


def coded(own, *moves, coin="CNY", memo="", state="", start=0):
    """An account that opens with code 1 and pays by 0, its balances closing."""
    rows = moved(*moves, codes=("1", "0"), own=own, start=start)
    return [[*row[:-1], coin, row[-1], memo if not place else "", state if not place else ""] for place, row in enumerate(rows)]


def asked_of(*rows, head=CODED):
    """(source row, field, whether the flag code is what is asked) of every question, and the rows that count."""
    plan = table_import.parse(lines(head, *rows), suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    questions = [(record["source_row"], json.loads(text)) for record in plan["records"]
                 if (text := record["details"].get("amount_sign_question"))]
    assert not any(key.startswith("_") for record in plan["records"] for key in record["details"])
    return [(row, question["field"], "另一个代码" in question["reason"]) for row, question in questions], plan["rows"]


@pytest.mark.parametrize("coin", ["CNY", "SYN-UNREAD"])
@pytest.mark.parametrize("up", [False, True])
def test_a_code_no_balance_shows_counts_against_the_other_and_asks_once(coin, up):
    """The rows of 0 close as paid; 1 only opens the accounts, so it is received, and one row asks for all of them."""
    rows = [*coded("SYN-OWN", 800, -100, -200, -50, coin=coin), *coded("SYN-TWO", 300, -20, -30, coin=coin)]
    questions, counted = asked_of(*(rows[::-1] if up else rows))
    ways = [("out" if row["payer_account"] in {"SYN-OWN", "SYN-TWO"} else "in", str(row["amount"])) for row in counted]
    expected = [("in", "800.00"), ("out", "100.00"), ("out", "200.00"), ("out", "50.00"), ("in", "300.00"), ("out", "20.00"), ("out", "30.00")]
    assert ways == (expected[::-1] if up else expected)
    # A row asks one thing: the first row of the unread currency asks about it, the next opening row about the code.
    assert questions == ([(4 if up else 2, "direction", True)] if coin == "CNY" else
                         [(2, "currency", False), (4 if up else 6, "direction", True)])


def test_one_account_of_an_unread_currency_asks_about_the_code_and_the_currency():
    """Its only opening row leaves the currency to the next row that writes it."""
    questions, counted = asked_of(*coded("SYN-OWN", 800, -100, -200, -50, coin="SYN-UNREAD"))
    assert questions == [(2, "direction", True), (3, "currency", False)] and len(counted) == 4


@pytest.mark.parametrize("chosen,expected", [([2], [(2, "currency", False)]), ([2, 3], [(2, "direction", True), (3, "currency", False)])])
def test_a_currency_is_left_only_to_a_row_the_chosen_scope_counts(chosen, expected):
    """Of a source of which only some rows are authorized, the others are held and ask nothing."""
    head, rows = [*FLAGGED, "币种", "余额"], [row[:7] for row in coded("SYN-OWN", 800, -100, -200, -50, coin="SYN-UNREAD")]
    raw = "\n".join(",".join(row) for row in (head, *rows)).encode()
    scope = {"rows": chosen, "sha": sha256(raw).hexdigest(), "extent": [len(rows) + 1, len(head)]}
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True,
                              _ordinary_source_posting=True, _posting_selection=scope)
    assert [record["source_row"] for record in plan["records"] if record["disposition"] == "accepted"] == chosen
    asked = [(record["source_row"], json.loads(text)) for record in plan["records"] if (text := record["details"].get("amount_sign_question"))]
    assert [(row, question["field"], "另一个代码" in question["reason"]) for row, question in asked] == expected


@pytest.mark.parametrize("coins,state,failed,expected", [
    (("SYN-X", "SYN-X", "CNY"), "", (6,), [(5, "currency", False), (7, "direction", True)]),
    (("CNY", "CNY", "CNY"), "", (5, 6), [(7, "direction", True)]),
    (("SYN-X", "CNY", "CNY"), "", (6,), [(5, "currency", False), (7, "direction", True)]),
    (("SYN-X", "CNY", "CNY"), "", (5,), [(6, "direction", True)]),
    # One status code on every row is one question; its row withheld, each row no balance proves asks for itself.
    (("CNY", "CNY", "CNY"), "9", (5,), [(2, "status", False), (6, "direction", True)]),
    (("CNY", "CNY", "CNY"), "9", (2,), [(row, "status", False) for row in (5, 6, 7)])])
def test_a_row_a_note_withholds_asks_nothing_and_leaves_no_question_unasked(coins, state, failed, expected):
    opened = [row for place, coin in enumerate(coins, 1) for row in coded(f"SYN-{place}", 800 + place, coin=coin)]
    rows = [[*row[:7], state] for row in (*coded("SYN-OWN", -100, -200, -50, start=1000), *opened)]
    notes = [[f"以上第{row}行交易失败", *[""] * 7] for row in failed]
    plan = table_import.parse(lines([*FLAGGED, "币种", "余额", "交易状态"], *rows, *notes), suffix=".csv", _structure_reading=True,
                              _auto_event_profile=True, _amount_sign=True, _ordinary_source_posting=True)
    assert [record["source_row"] for record in plan["records"][:6] if record["disposition"] != "accepted"] == list(failed)
    asked = [(record["source_row"], json.loads(text)) for record in plan["records"]
             if record["disposition"] == "accepted" and (text := record["details"].get("amount_sign_question"))]
    assert [(row, question["field"], "另一个代码" in question["reason"]) for row, question in asked] == expected


@pytest.mark.parametrize("case", ["reversed", "pending", "held"])
def test_a_first_row_that_cannot_ask_leaves_the_code_to_the_next(case):
    first = coded("SYN-OWN", 800, -100, -200, memo={"held": "冻结"}.get(case, ""), state={"pending": "处理中"}.get(case, ""))
    if case == "reversed":
        first = [["2024-01-01 09:00:00", "SYN-OWN", "SYN-PEER", "1", "70.00", "CNY", "70.00", "", ""],
                 ["2024-01-01 09:05:00", "SYN-OWN", "SYN-PEER", "0", "70.00", "CNY", "0.00", "冲正", ""],
                 *coded("SYN-OWN", -100, -200, start=0)]
    questions, _ = asked_of(*first, *coded("SYN-TWO", 300, -20, -30))
    assert [row for row, _, of_code in questions if of_code] == [len(first) + 2]


@pytest.mark.parametrize("missing", [0, 1])
def test_a_row_that_is_held_on_one_sheet_leaves_the_code_to_another_sheet(missing):
    """The first sheet's opening row has no time or no own account, so it does not count and asks nothing."""
    from openpyxl import Workbook
    held = coded("SYN-OWN", 800, -100, -200)
    held[0][missing] = ""
    book, stored = Workbook(), io.BytesIO()
    book.remove(book.active)
    for name, rows in (("甲", held), ("乙", coded("SYN-TWO", 300, -20, -30))):
        sheet = book.create_sheet(name)
        for row in (CODED, *rows):
            sheet.append(row)
    book.save(stored)
    plan = table_import.parse(io.BytesIO(stored.getvalue()), suffix=".xlsx", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    asked = [(record["member_path"][-1], record["source_row"]) for record in plan["records"]
             if "另一个代码" in record["details"].get("amount_sign_question", "")]
    assert asked == [("2", 2)]


@pytest.mark.parametrize("last,expected", [
    # The only row of a currency nobody can read asks about it, and leaves the code to the next.
    ([coded("SYN-3", 800)], [(5, "currency", False), (6, "direction", True)]),
    # With no other row to ask about the code either, the currency is asked: money of no known currency counts nowhere.
    ([], [(5, "currency", False)])])
def test_a_code_never_takes_the_place_of_a_currency_only_one_row_can_ask_about(last, expected):
    paid = coded("SYN-OWN", -100, -200, -50, start=1000)
    questions, counted = asked_of(*paid, *coded("SYN-TWO", 800, coin="SYN-UNREAD"), *(row for rows in last for row in rows))
    assert questions == expected and len(counted) == 4 + len(last)


def test_a_currency_another_row_turns_out_to_name_is_asked_where_it_is_left_open():
    """The second row of the unread currency writes what was booked, so only the first leaves its currency open."""
    head = [*CODED[:7], "入账金额", "入账币种"]
    rows = [*coded("SYN-OWN", -100, -200, -50, start=1000), *coded("SYN-TWO", 800, coin="SYN-UNREAD"), *coded("SYN-3", 800, coin="SYN-UNREAD")]
    booked = [["", ""]] * 4 + [["800.00", "CNY"]]
    questions, counted = asked_of(*([*row[:7], *more] for row, more in zip(rows, booked)), head=head)
    assert questions == [(5, "currency", False), (6, "direction", True)]
    assert [row["currency"] for row in counted] == ["CNY", "CNY", "CNY", "SYN-UNREAD", "CNY"]


def test_two_codes_the_balances_both_show_ask_nothing():
    questions, counted = asked_of(*coded("SYN-OWN", 5, -3, -7, 9, start=100))
    assert not questions and len(counted) == 4


def test_two_codes_wait_where_the_balances_leave_a_choice_or_do_not_close():
    head, waits = [*FLAGGED, "余额"], ("missing_direction", "direction")
    # One code and one moment: 5 paid twice reads as well as 5 received twice from the other end.
    assert set(read(head, moved(-5, -5, -5, day="2024-01-01"))) == {waits}
    # One row alone reads itself and no other.
    gap = moved(5, -3, 9)
    gap[2][5] = "7777.00"
    assert read(head, gap) == [waits, ("out", "3.00", "CNY", "direction"), waits]
    # A code whose rows no balance explains gets no meaning from the other's.
    odd = moved(-3, -7, -2, 9, 4)
    odd[3][5], odd[4][5] = "7000.00", "9000.00"
    assert [row[0] for row in read(head, odd)] == ["out", "out", "out", "missing_direction", "missing_direction"]


def test_a_row_of_two_parties_that_waits_names_its_currency():
    head = ["交易时间", "付款账号", "收款账号", "交易金额", "币种"]
    plan = table_import.parse(lines(head, *(["2024-01-01 10:00:00", "SYN-A", "SYN-B", "-5.00", coin] for coin in ("人民币", "", "美元", "未知"))),
                              suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    found = [(record["reason_code"], record["details"].get("canonical_currency")) for record in plan["records"]]
    assert found[:2] == [("negative_amount", "CNY")] * 2 and {coin for _, coin in found[2:]} <= {None, "USD"}


@pytest.mark.parametrize("coin,named", [("CNY", "CNY"), ("", "CNY"), ("美元", "USD")])
def test_a_row_that_waits_for_its_direction_or_its_status_names_its_currency(coin, named):
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "交易币种", "余额", "交易状态"]
    rows = [["2024-01-01 10:00:00", "SYN-OWN", "SYN-PEER", "进", "5.00", coin, "100.00", "成功"],
            ["2024-01-02 10:00:00", "SYN-OWN", "SYN-PEER", "出", "7.00", coin, "100.00", "处理中"],
            ["2024-01-03 10:00:00", "SYN-OWN", "SYN-PEER", "出", "9.00", coin, "91.00", "成功"],
            ["2024-01-04 10:00:00", "SYN-OWN", "SYN-PEER", "", "2.00", coin, "", "成功"]]
    plan = table_import.parse(lines(head, *rows), suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=True)
    waits = [(json.loads(record["details"]["amount_sign_question"])["field"], record["details"].get("canonical_currency"))
             for record in plan["records"] if record["disposition"] == "unresolved"]
    assert waits == [("status", named), ("direction", named)]


def test_the_class_of_a_reversal_says_nothing_of_the_signs():
    """消费 beside 冲正 is the purchase taken back: it named every plus of the card as paid, and turned the table."""
    head = [PLAIN[0], "本方卡号", *PLAIN[2:], "摘要"]
    rows = [[f"2024-01-0{day} 10:00:00", CARD, "SYN-PEER", *cells] for day, cells in enumerate((
        ("转账", "500.00", ""), ("转账", "-200.00", ""), ("转账", "300.00", ""), ("转账", "-50.00", ""), ("消费", "88.00", "冲正")), 1)]
    assert [row[-1] for row in read(head, rows)] == ["direction"] * 5
    assert {row[0] for row in read(head, rows)} == {"missing_direction", "negative_amount"}
    # The purchases themselves say it, and the reversal stands on neither side.
    paid = [[*row[:3], "消费", f"-{amount}.00", ""] for row, amount in zip(rows, range(10, 15))]
    assert [row[0] for row in read(head, [*paid, [*rows[4][:3], "消费", "99.00", "冲正"]])] == ["out"] * 5 + ["in"]
    # Where no row has a sign it moves against its class, if that states a direction (消费 alone does not, ruling of 2026-12-29).
    assert [row[0] for row in read(head, [[*row[:3], "取现", "20.00", ""] for row in rows[:3]] + [[*rows[4][:3], "取现", "88.00", "冲正"]])] == ["out"] * 3 + ["in"]
    assert {row[0] for row in read(head, [[*row[:3], "消费", "20.00", ""] for row in rows[:3]] + [rows[4]])} == {"missing_direction"}


def account(cells, balance, owed):
    """The rows of (written cells, signed movement of the account), with the balance after each."""
    rows = []
    for day, (written, movement) in enumerate(cells, 1):
        balance += -movement if owed else movement
        rows.append([f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", *written, f"{balance}.00"])
    return rows


@pytest.mark.parametrize("owed", [False, True])
def test_a_row_without_a_flag_reads_the_balance_as_the_flags_around_it_do(owed):
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额"]
    found = read(head, account([(("出", "20.00"), -20), (("出", "30.00"), -30), (("", "40.00"), -40), (("进", "100.00"), 100),
                              (("出", "15.00"), -15)], 5000, owed))
    assert [row[0] for row in found] == ["out", "out", "out", "in", "out"]
    # Money owed rises with a payment. Nothing names it so: the book asks, and the row without a flag.
    assert [row[-1] for row in found] == ([None, "direction", "direction", None, None] if owed else [None] * 5)


NOTATION = [(("", f"-{step}0.00"), -10 * step) for step in range(1, 10)]


@pytest.mark.parametrize("payments", [3, 8, 9])
@pytest.mark.parametrize("balances", [None, False, True])
def test_one_plus_never_turns_a_column_that_writes_its_payments_with_a_minus(payments, balances):
    cells = [*NOTATION[:payments], (("", "5.00"), 5), (("100.00", ""), 100)]
    head = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额"]
    rows = [[*row[:5], "" if balances is None else row[5]] for row in account(cells, 5000, bool(balances))]
    found = read(head, rows)
    assert [row[0] for row in found] == ["out"] * payments + ["in", "in"]
    # Three balances settle it; without them, or where they run against the columns, the table asks once.
    assert [row[-1] for row in found].count("direction") == (0 if balances is False else 1)


@pytest.mark.parametrize("owed", [False, True])
def test_a_refund_in_a_column_of_payments_is_never_read_as_a_payment(owed):
    head = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额"]
    found = read(head, account([(("", "20.00"), -20), (("", "30.00"), -30), (("", "-10.00"), 10), (("", "40.00"), -40),
                              (("100.00", ""), 100)], 5000, owed))
    assert [row[0] for row in found] == ["out", "out", "in", "out", "in"]
    assert [row[-1] for row in found].count("direction") == owed


def test_an_address_is_an_account_and_a_name_is_none():
    head = ["交易时间", "本方账号", "对方账号", "对手账号", "收付标志", "交易金额"]
    row = ["2024-01-01 10:00:00", "SYN-OWN", "name@example.test", "2088000000000001", "出", "5.00"]
    for other, marked in (("name@example.test", True), ("合成甲", False)):
        plan = table_import.parse(lines(head, [*row[:2], other, *row[3:]]), suffix=".csv", _structure_reading=True, _auto_event_profile=True)
        assert ("identity_conflict" in plan["records"][0]["details"]) == marked
        assert plan["rows"][0]["payee_account"] == (other if marked else row[3])


@pytest.mark.parametrize("place", [1, 5])
def test_two_balances_around_a_blank_one_raise_a_question_and_turn_nothing(place):
    """Three rows whose signs their balances deny, with nothing to read in the middle: no two rows stand side by side."""
    moves = [("转账", -21), ("转账", -249), ("转账", 357)]
    rows = turned(moves)
    rows[1][place] = ""
    found = read([*PLAIN, "余额"], rows)
    assert [row[-1] for row in found if row[0] in {"in", "out"}].count("direction") == 1
    # A deposit that runs up the page within one day adds in no known order: it counts as it did, and as nothing
    # shows what a plus means the table asks once.
    held = [["2024-01-05", "SYN-OWN", "SYN-PEER", "转账", amount, balance]
            for amount, balance in (("100.00", "5170.00"), ("-30.00", ""), ("100.00", "5100.00"))]
    assert [(row[0], row[-1]) for row in read([*PLAIN, "余额"], held)] == [
        ("in", "direction"), ("out", None), ("in", None)]


def test_sparse_balances_of_money_owed_never_turn_the_classes_of_a_card():
    kinds = [("消费", 120), ("消费", 45), ("还款", -300), ("取现", 60), ("消费", 81), ("消费", 33), ("还款", -500), ("消费", 19), ("消费", 77)]
    rows, balance = [], 5000
    for day, (kind, amount) in enumerate(kinds, 1):
        balance += amount
        rows.append([f"2024-01-{day:02d} 10:00:00", CARD, "SYN-PEER", kind, f"{amount}.00", f"{balance}.00" if day in {2, 4, 6, 9} else ""])
    head = [PLAIN[0], "本方卡号", *PLAIN[2:], "余额"]
    assert [row[0] for row in read(head, rows)] == ["out" if amount > 0 else "in" for _, amount in kinds]
    # Without a class nothing tells a card's debt from money held.
    assert {row[-1] for row in read(head, [[*row[:3], "转账", *row[4:]] for row in rows])} == {"direction"}


@pytest.mark.parametrize("owed", [False, True])
def test_a_column_half_minus_with_no_other_column_beside_it_asks_once(owed):
    """支出 20, -5, 30, -7: money held that takes refunds, or money owed that writes its payments with a minus."""
    head = ["交易时间", "本方账号", "对方账号", "收入金额", "支出金额", "余额"]
    cells = [(("", "20.00"), -20), (("", "-5.00"), 5), (("", "30.00"), -30), (("", "-7.00"), 7)]
    assert [row[-1] for row in read(head, account(cells, 5000, owed))].count("direction") == 1


def test_a_reversal_moves_as_the_rest_of_a_book_of_money_owed():
    head = ["交易时间", "本方卡号", "对方账号", "收付标志", "交易金额", "余额", "交易类型", "摘要"]
    cells = [("消费", "出", "120.00", -120, ""), ("消费", "出", "45.00", -45, ""), ("还款", "进", "300.00", 300, ""),
             ("取现", "出", "60.00", -60, ""), ("消费", "出", "81.00", -81, ""), ("还款", "出", "88.00", -88, "冲正")]
    rows = [[row[0], CARD, *row[2:], kind, word] for row, (kind, _, _, _, word) in zip(
        account([((flag, amount), moved) for _, flag, amount, moved, _ in cells], 5000, True), cells)]
    found = read(head, rows)
    assert [row[0] for row in found] == ["out", "out", "in", "out", "out", "out"] and found[-1][-1] == "direction"


def test_a_refund_whose_flag_agrees_is_not_turned_by_the_balance_of_money_owed():
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "收入金额", "支出金额", "余额"]
    found = read(head, account([(("出", "", "20.00"), -20), (("出", "", "30.00"), -30), (("出", "", "40.00"), -40),
                                (("进", "100.00", ""), 100), (("进", "", "-30.00"), 30)], 5000, True))
    assert [row[0] for row in found] == ["out", "out", "out", "in", "in"]


@pytest.mark.parametrize("ordinary", range(1, 8))
def test_a_reversal_of_money_owed_keeps_its_flag_where_a_day_holds_several_rows(ordinary):
    """Only a date: the moments give no order, and the rows still say whose balance it is."""
    head = ["交易日期", "本方卡号", "对方账号", "交易类型", "收付标志", "交易金额", "余额", "摘要"]
    cells = [("消费", 120), ("消费", 45), ("还款", -300), ("消费", 60), ("消费", 81), ("消费", 33), ("消费", 19)][:ordinary]
    cells.insert(min(ordinary, 6), ("消费", -88))
    rows, balance = [], 5000
    for place, (kind, owed) in enumerate(cells):
        balance += owed
        rows.append(["2024-01-05", CARD, "SYN-PEER", kind, "出" if owed > 0 else "进", f"{abs(owed)}.00", f"{balance}.00",
                     "冲正" if owed == -88 else ""])
    found = read(head, rows)
    if ordinary == 1:  # The one balance there is speaks against the flag, and nothing says whose it is.
        assert [(row[0], row[-1]) for row in found] == [("out", None), ("out", "direction")]
    else:
        assert [row[0] for row in found] == ["out" if owed > 0 else "in" for _, owed in cells]


@pytest.mark.parametrize("cells", [
    [("05", 1000), ("05", 1000), ("05", 1000), ("05", 1000), ("05", 500), ("05", -200, "冲正"), ("05", 200), ("05", 500)],
    [("02", 100), ("02", 100), ("02", 100), ("03", -1000, "冲正"), ("04", -1000), ("05", 100)],
    [("02", 300), ("02", 300), ("02", -300, "冲正"), ("03", -300), ("03", 500), ("03", 500)]])
def test_equal_amounts_of_one_day_do_not_hide_whose_balance_it_is(cells):
    """A day's first row may seem to follow its last where the amounts are equal; the rows in their order do not."""
    head = ["交易日期", "本方卡号", "对方账号", "交易类型", "收付标志", "交易金额", "余额", "摘要"]
    rows, balance = [], 12000
    for day, owed, *word in cells:
        balance += owed
        rows.append([f"2024-01-{day}", CARD, "SYN-PEER", "消费" if owed > 0 or word else "还款", "出" if owed > 0 else "进",
                     f"{abs(owed)}.00", f"{balance}.00", *(word or [""])])
    found = read(head, rows)
    assert [row[0] for row in found] == ["out" if owed > 0 else "in" for _, owed, *_ in cells]
    assert "direction" in {row[-1] for row in found}


def test_a_reversal_printed_out_of_its_order_is_never_turned_without_a_question():
    """A day printed by amount: beside an equal payment the reversal closes the other way, and the day says neither."""
    head = ["交易日期", "本方卡号", "对方账号", "交易类型", "收付标志", "交易金额", "余额", "摘要"]
    posted = [("01", "出", "500", "11500", ""), ("02", "出", "50", "11450", ""), ("02", "出", "100", "11350", ""),
              ("02", "进", "50", "11400", "冲正"), ("02", "出", "88", "11312", ""), ("03", "出", "20", "11292", "")]
    def found(order):
        rows = [posted[place] for place in order]
        return [(row[0], row[-1]) for row in read(head, [[f"2024-01-{day}", CARD, f"SYN-{balance}", "消费", flag, amount, balance, word]
                                                         for day, flag, amount, balance, word in rows])]
    assert found([0, 1, 3, 4, 2, 5])[2][1] == "direction"
    assert found(range(6)) == [("in" if row[1] == "进" else "out", None) for row in posted]


# A wage first, then purchases written as plus and one refund written as minus: (type, what moved, as written).
MIXED = (("工资", 800000, 800000), ("消费", -3000, 3000), ("消费", -1250, 1250), ("消费", -9900, 9900), ("消费", -4500, 4500),
         ("退货", 1990, -1990), ("消费", -700, 700))


def first_rows(book, *, typed=False, newest=False, start=1_000_000, balances=True):
    """What the reading makes of a book whose signs are no way of its own, oldest row first."""
    held, rows = start, []
    for day, (kind, moved, written) in enumerate(book, 1):
        held += moved
        rows.append([f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", kind if typed else "", f"{written / 100:.2f}",
                     f"{held / 100:.2f}" if balances else ""])
    found = read([*PLAIN, "余额"], rows[::-1] if newest else rows)
    return found[::-1] if newest else found


@pytest.mark.parametrize("newest", (False, True))
@pytest.mark.parametrize("typed", (False, True))
def test_the_first_row_of_a_book_is_never_read_silently_by_the_signs_of_the_others(typed, newest):
    first, *rest = first_rows(MIXED, typed=typed, newest=newest)
    assert first[1:] == ("8000.00", "CNY", "direction")
    assert [row[0] for row in rest] == ["out", "out", "out", "out", "in", "out"]
    if typed:
        assert first[0] == "in"  # Its own class says what it is, whatever a plus means elsewhere.


@pytest.mark.parametrize("newest", (False, True))
def test_a_first_row_asks_where_the_balances_show_its_signs_both_ways(newest):
    """A refund and one reversal alone bear a minus; the rest are written without a sign."""
    moved = (5200, -3000, -1250, -9900, 300000, -4500, -880, -6000, -7700, -2600, 12000, -3140, -990)
    book = [("", way, -abs(way) if place in (0, 6) else abs(way)) for place, way in enumerate(moved)]
    first, *rest = first_rows(book, newest=newest)
    assert first[1:] == ("52.00", "CNY", "direction")
    assert [row[0] for row in rest] == ["out" if way < 0 else "in" for way in moved[1:]]


@pytest.mark.parametrize("newest", (False, True))
def test_a_break_in_the_balances_leaves_its_next_row_to_a_question(newest):
    rows, held = [], 1_000_000
    for day, (moved, written) in enumerate([way[1:] for way in MIXED[1:]] + [(800000, 800000)] + [way[1:] for way in MIXED[1:]], 1):
        held += moved + (55555 if day == 7 else 0)
        rows.append([f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", "", f"{written / 100:.2f}", f"{held / 100:.2f}"])
    found = read([*PLAIN, "余额"], rows[::-1] if newest else rows)
    found = found[::-1] if newest else found
    assert found[6][1:] == ("8000.00", "CNY", "direction") and found[0][-1] == "direction"
    # The row printed first asks once what the signs of the whole table mean.
    assert [row[-1] for row in found[7:]] == [None] * 5 + (["direction"] if newest else [None])


@pytest.mark.parametrize("newest", (False, True))
def test_two_balances_that_bear_a_minus_out_let_the_first_row_stand_on_its_sign(newest):
    for first in (800000, -800000):
        book = [("", way, way) for way in (first, -3000, 1250, -700)]
        assert [(row[0], row[-1]) for row in first_rows(book, newest=newest)] == [
            ("in" if first > 0 else "out", None), ("out", None), ("in", None), ("out", None)]
        # One minus is too few to say what a minus means here.
        found = first_rows(book[:3], newest=newest)
        assert [row[0] for row in found[1:]] == ["out", "in"] and [row[-1] for row in found] == ["direction", None, None]


def test_each_account_of_a_table_has_a_first_row_of_its_own():
    rows, held = [], {"SYN-OWN": 1_000_000, "SYN-TWO": 500_000}
    for own in held:
        for _, moved, written in MIXED:
            held[own] += moved
            rows.append([f"2024-01-{len(rows) + 1:02d} 10:00:00", own, "SYN-PEER", "", f"{written / 100:.2f}", f"{held[own] / 100:.2f}"])
    found = read([*PLAIN, "余额"], rows)
    assert [place for place, row in enumerate(found) if row[-1]] == [0, 7]


def printed(head, rows, newest):
    """The reading of rows given oldest first, printed either way round."""
    found = read(head, rows[::-1] if newest else rows)
    return found[::-1] if newest else found


def asking(found):
    return [place for place, row in enumerate(found) if row[-1] == "direction"]


NEWEST = pytest.mark.parametrize("newest", (False, True))
APART = [("30.00", "500.00"), ("45.00", "99.00"), ("8000.00", "13000.00"), ("-19.90", "700.00")]


@NEWEST
@pytest.mark.parametrize("balances", (True, False))
def test_a_table_nothing_explains_asks_once_on_its_earliest_row(balances, newest):
    for owns in (["SYN-A", "SYN-B", "SYN-C", "SYN-D"], ["SYN-OWN"] * 4):
        rows = [[f"2024-01-{day:02d} 10:00:00", own, "SYN-PEER", "", amount, balance if balances else ""]
                for day, (own, (amount, balance)) in enumerate(zip(owns, APART), 1)]
        assert asking(printed([*PLAIN, "余额"], rows, newest)) == [0]
        assert asking(printed(PLAIN, [row[:5] for row in rows], newest)) == [0]
        # What a person wrote beside a payment explains nothing.
        assert asking(printed([*PLAIN, "摘要"], [[*row[:5], "消费"] for row in rows], newest)) == [0]


@NEWEST
@pytest.mark.parametrize("place,cell,first", ((0, "", 1), (1, "", 1), (5, "USDX", 0)))
def test_the_question_of_a_table_stands_on_a_row_that_enters_the_ledger(place, cell, first, newest):
    """The first row names no time or no account. One whose currency nobody can read counts, its currency open, and asks
    for that currency alone: the answer reaches no row in CNY, so these ask too (ruling of 2027-01-02)."""
    rows = [[f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", "", amount, "CNY"] for day, (amount, _) in enumerate(APART, 1)]
    rows[0][place] = cell
    found = printed([*PLAIN, "币种"], rows, newest)
    assert (found[0][0] in {"in", "out"}) == (first == 0)
    assert [place for place in asking(found) if found[place][0] in {"in", "out"}] == ([0, 1] if cell == "USDX" else [first])


@NEWEST
def test_rows_without_a_balance_ask_once_on_the_earliest_of_their_account(newest):
    held, rows = 1_000_000, []
    for place, (_, moved, written) in enumerate((*MIXED, ("消费", -810, 810))):
        held += moved
        # A date alone: the page tells which of the first day's two rows came first.
        rows.append([f"2024-01-{max(place, 1):02d}", "SYN-OWN", "SYN-PEER", "", f"{written / 100:.2f}", "" if place < 2 else f"{held / 100:.2f}"])
    found = printed([*PLAIN, "余额"], rows, newest)
    assert found[0][1:] == ("8000.00", "CNY", "direction") and found[1][-1] is None


@NEWEST
def test_a_class_on_the_first_blank_row_does_not_answer_for_the_next(newest):
    held, rows = 1_000_000, []
    for day, (kind, moved, written) in enumerate(
            (("工资", 800000, 800000), ("", -3000, 3000), ("", 5000, 5000), ("", 700, 700), ("", -1990, -1990), ("", 60, 60)), 1):
        held += moved
        rows.append([f"2024-01-{day:02d} 10:00:00", "SYN-OWN", "SYN-PEER", kind, f"{written / 100:.2f}", "" if day < 3 else f"{held / 100:.2f}"])
    found = printed([*PLAIN, "余额"], rows, newest)
    assert found[0] == ("in", "8000.00", "CNY", None) and found[1][-1] == "direction"


def test_classes_that_agree_or_a_flag_leave_nothing_to_ask():
    assert asking(read(PLAIN, plain(("消费", "-30.00"), ("转账", "100.00"), ("转账", "-5.00")))) == []
    assert asking(read([*PLAIN[:3], "收付标志", "交易金额"], plain(("出", "30.00"), ("进", "100.00"), ("出", "5.00")))) == []
    assert asking(read([*PLAIN[:3], "收入金额", "支出金额"], plain(("", "30.00"), ("100.00", ""), ("", "5.00")))) == []


@NEWEST
def test_a_column_that_writes_every_amount_with_a_minus_tells_no_first_row(newest):
    book = [("", way, -abs(way)) for way in (800000, -3000, -1250, -9900, -4500)]
    assert [row[-1] for row in first_rows(book, newest=newest)] == ["direction", None, None, None, None]


@NEWEST
def test_a_column_of_minuses_is_explained_by_no_gap_and_by_no_other_rows_class(newest):
    rows = [["2024-01-01 10:00:00", "SYN-OWN", "SYN-PEER", "", "-8000.00", "18000.00"],
            ["2024-01-02 10:00:00", "SYN-OWN", "SYN-PEER", "", "-30.00", ""],
            ["2024-01-03 10:00:00", "SYN-OWN", "SYN-PEER", "", "-12.50", "17957.50"]]
    assert asking(printed([*PLAIN, "余额"], rows, newest)) == [0]
    for row in rows[1:]:
        row[3] = "消费"
    assert asking(printed([*PLAIN, "余额"], rows, newest)) == [0]
    assert asking(printed(PLAIN, [row[:5] for row in rows], newest)) == [0]
    card = bill(("", "-8000.00"), ("转入", "-30.00"), ("", "-12.50"))
    assert asking(printed(BILL, card, newest)) == [0]


TITLED = ["交易时间", "卡号", "商户名称", "交易金额", "摘要"]


def titled(head, rows, *, reading=True, newest=False, bases=None):
    """[(way, whether its direction is asked)] of each row of a table titled a credit card's bill."""
    if newest:
        rows = rows[::-1]
    raw = "\n".join([",".join(["信用卡账单（合成）", *[""] * (len(head) - 1)]), *map(",".join, [head, *rows]), ""]).encode()
    plan = table_import.parse(raw, suffix=".csv", _structure_reading=True, _auto_event_profile=True, _amount_sign=reading)
    flows = {row["_source_row"]: row for row in plan["rows"]}
    records = [r for r in plan["records"] if r["disposition"] != "auxiliary"]
    assert len(flows) == len(plan["rows"]) == len(records) == len(rows)
    assert set(flows) == {r["record_no"] for r in records}
    found = []
    for n, (record, cells) in enumerate(zip(records, rows, strict=True), 3):
        flow, details = flows[record["record_no"]], record["details"]
        assert record["source_row"] == n and record["disposition"] == "accepted"
        assert str(flow["trade_time"]) == cells[0] and flow["self_account"] == CARD
        assert (flow["amount"], flow["currency"]) == (abs(Decimal(cells[3])), "CNY")
        if "余额" in head:
            assert flow["balance"] == Decimal(cells[head.index("余额")])
        assert (flow["payer_account"] == CARD) != (flow["payee_account"] == CARD)
        assert (details["source_book_kind"], details["source_book_named_by"]) == ("liability", "title")
        if "amount_sign_question" in details:
            assert json.loads(details["amount_sign_question"])["field"] == "direction"
        found.append(("in" if flow["payee_account"] == CARD else "out", "amount_sign_question" in details))
    if bases is not None:
        assert [r["details"]["direction_basis"] for r in (records[::-1] if newest else records)] == bases
        owners = [str(r["source_row"]) for r in records if "amount_sign_question" in r["details"]
                  and r["details"]["direction_basis"] == "source_card_action"]
        for record in records:
            details = record["details"]
            if owners and details["direction_basis"] == "source_card_action" and "amount_sign_question" not in details:
                assert owners == [details["direction_asked_by"]]
            else:
                assert "direction_asked_by" not in details
    return found[::-1] if newest else found


@NEWEST
def test_a_bill_read_by_its_summaries_alone_counts_and_asks_once(newest):
    def bill_of(*more):
        rows = [[f"2024-01-0{day} 10:00:00", CARD, SHOP, amount, words] for day, (amount, words) in enumerate(
            (("100.00", "消费"), ("50.00", "消费"), ("-120.00", "还款"), ("8.00", "")), 1)]
        return [[*row, *cells] for row, cells in zip(rows, zip(*more))] if more else rows
    ways = ["out", "out", "in", "out"]
    # F53 v32: the opener has no preceding balance. Only one later repayment
    # has a minus, so the opening purchase still rests on its summary alone.
    balances = ["1100.00", "1150.00", "1030.00", "1038.00"]
    for more, heads, asks, current, bases in (
            ((), [], [0], [0], ["source_card_action"] * 4),
            ((balances,), ["余额"], [], [0], ["source_card_action"] + ["source_running_balance"] * 3),
            ((["消费", "消费", "退货", "消费"],), ["交易类型"], [], [], ["source_amount_sign"] * 4)):
        rows = bill_of(*more)
        found = titled([*TITLED, *heads], rows, reading=31, newest=newest)
        assert [way for way, _ in found] == ways and [place for place, (_, asked) in enumerate(found) if asked] == asks, heads
        found = titled([*TITLED, *heads], rows, newest=newest, bases=bases)
        assert [way for way, _ in found] == ways and [place for place, (_, asked) in enumerate(found) if asked] == current, heads

    # A second independent fall by 7.03 and the positive steps now prove the opener.
    rows = [*bill_of(balances), ["2024-01-05 10:00:00", CARD, SHOP, "-7.03", "还款", "1030.97"]]
    found = titled([*TITLED, "余额"], rows, newest=newest, bases=["source_amount_sign"] + ["source_running_balance"] * 4)
    assert found == [(way, False) for way in [*ways, "in"]]


@NEWEST
@pytest.mark.parametrize("written,ways", (
    # The bill writes what was spent with a minus.
    ((("-100.00", "消费"), ("-50.00", "消费"), ("-30.00", "取现"), ("120.00", "还款")), ["out", "out", "out", "in"]),
    # One row's word opposes its sign.
    ((("100.00", "消费"), ("50.00", "消费"), ("-30.00", "消费"), ("-120.00", "还款")), ["out", "out", None, "in"]),
    # A purchase taken back came in.
    ((("100.00", "消费"), ("50.00", "消费"), ("-20.00", "消费冲正"), ("-120.00", "还款")), ["out", "out", "in", "in"]),
))
def test_a_bill_whose_words_oppose_its_signs_still_counts_every_row(written, ways, newest):
    rows = [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *cells] for day, cells in enumerate(written, 1)]
    found = titled(TITLED, rows[::-1] if newest else rows)
    found = found[::-1] if newest else found
    assert all(way in ({"in", "out"} if due is None else {due}) for (way, _), due in zip(found, ways))
    assert [place for place, (_, asked) in enumerate(found) if asked] == [0]


def test_one_purchase_whose_debt_fell_follows_its_balance_and_asks():
    debt, rows = 100000, []
    for day, (amount, words, moved) in enumerate([("10.00", "消费", 1000)] * 5 + [("-13.00", "还款", -1300)] + [("10.00", "消费", 1000)] * 5
                                                 + [("20.00", "消费", -2000)] + [("10.00", "消费", 1000)] * 2, 1):
        debt += moved
        rows.append([f"2024-01-{day:02d} 10:00:00", CARD, SHOP, amount, words, f"{debt / 100:.2f}"])
    found = titled([*TITLED, "余额"], rows)
    assert found[11] == ("in", True) and [way for way, _ in found] == ["out"] * 5 + ["in"] + ["out"] * 5 + ["in"] + ["out"] * 2


def owing(rows, start, step, *more):
    """The rows of a bill, [(amount, action, way)], with a balance that moves by ``step`` for money spent."""
    held, table = start, []
    for day, (amount, action, way) in enumerate(rows, 1):
        held += step * abs(Decimal(amount)) * (1 if way == "out" else -1)
        table.append([f"2024-01-{day:02d} 10:00:00", CARD, SHOP, amount, action, *([action] if more else []), f"{held:.2f}"])
    return table


@pytest.mark.parametrize("start,step", ((-1000, -1), (9000, -1)))
@pytest.mark.parametrize("classed", (True, False))
@pytest.mark.parametrize("sign", (1, -1))
def test_a_bill_whose_balances_deny_every_purchase_writes_the_credit_left(start, step, classed, sign):
    rows = [(f"{sign * amount}.00", action, way) for amount, action, way in (
        (100, "消费", "out"), (50, "消费", "out"), (-30, "还款", "in"), (20, "消费", "out"), (40, "消费", "out"))]
    head = [*TITLED, *(["交易类型"] if classed else []), "余额"]
    cells = owing(rows, start, step, *([1] if classed else []))
    for newest in (False, True):
        found = titled(head, cells, reading=31, newest=newest)
        assert found == [("out", True), ("out", False), ("in", False), ("out", False), ("out", False)]
        # Only the bank's classes can prove the opener here. The first
        # balance that needs turning is the 50.00 purchase, in either order.
        bases = ["source_amount_sign" if classed else "source_card_action"] + ["source_card_action"] * 4
        found = titled(head, cells, newest=newest, bases=bases)
        assert found == [("out", not classed), ("out", classed), ("in", False), ("out", False), ("out", False)]


def test_a_class_against_the_proved_sign_of_a_bill_counts_and_asks():
    rows = [[f"2024-01-{day:02d} 10:00:00", CARD, SHOP, amount, "", "消费"] for day, amount in enumerate(
        [f"{n}.00" for n in range(10, 21)] + ["-30.00"], 1)]
    assert titled([*TITLED, "交易类型"], rows) == [("out", False)] * 11 + [("out", True)]
    # Too few classes, and they disagree on the signs: one question.
    rows = [[f"2024-01-0{day} 10:00:00", CARD, SHOP, amount, "", kind] for day, (amount, kind) in enumerate(
        (("-74.00", "取现"), ("94.00", "消费"), ("52.00", "手续费")), 1)]
    assert titled([*TITLED, "交易类型"], rows) == [("out", True), ("out", False), ("out", False)]


@pytest.mark.parametrize("written,ways", (
    ((("-25.00", "还款"), ("-22.00", "其他"), ("-31.00", "还款")), ["in"] * 3),
    ((*((f"{n}.00", "消费") for n in range(10, 19)), ("-30.00", "消费"), ("-66.00", "其他")), ["out"] * 10 + ["in"]),
))
def test_a_row_without_a_word_still_counts_by_the_signs_of_its_bill(written, ways):
    found = titled(TITLED, [[f"2024-01-{day:02d} 10:00:00", CARD, SHOP, *cells] for day, cells in enumerate(written, 1)])
    assert [way for way, _ in found] == ways and [asked for _, asked in found] == [True] + [False] * (len(ways) - 1)


@pytest.mark.parametrize("why,head,rows,ways,asked", (
    ("its own balance", ["余额"], (("100.00", "消费", "1100.00"), ("50.00", "消费", "1150.00"), ("30.00", "消费撤销", "1120.00"),
                                 ("40.00", "消费", "1160.00")), ["out", "out", "in", "out"], [0]),
    ("a bill that writes purchases with a minus", ["余额"], (
        ("-100.00", "消费", "1100.00"), ("-50.00", "消费", "1150.00"), ("30.00", "消费撤销", "1120.00"), ("-40.00", "消费", "1160.00")),
     ["out", "out", "in", "out"], [0]),
    ("what its classes prove of the signs", ["交易类型"], (("-100.00", "超市", "消费"), ("-50.00", "超市", "消费"), ("30.00", "超市", "消费撤销")),
     ["out", "out", "in"], []),
    ("the word it takes back", [], (("100.00", "消费"), ("50.00", "消费"), ("30.00", "消费撤销"), ("20.00", "还款")),
     ["out", "out", "in", "in"], [0]),
))
def test_a_purchase_taken_back_on_a_bill_is_received(why, head, rows, ways, asked):
    cells = [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *row] for day, row in enumerate(rows, 1)]
    found = titled([*TITLED, *head], cells, reading=31)
    assert [way for way, _ in found] == ways and [n for n, (_, ask) in enumerate(found) if ask] == asked, why
    found = titled([*TITLED, *head], cells)
    if head == ["交易类型"]:
        # The sole plus is the reversal. It cannot supply the other sign.
        assert found == [("out", True), ("out", False), ("in", False)]
        supported = [*cells, ["2024-01-04 10:00:00", CARD, SHOP, "5.05", "超市", "退款"]]
        found = titled([*TITLED, *head], supported,
                       bases=["source_amount_sign"] * 2 + ["source_card_action", "source_amount_sign"])
        assert found == [(way, False) for way in [*ways, "in"]]
    else:
        assert [way for way, _ in found] == ways and [n for n, (_, ask) in enumerate(found) if ask] == asked, why


@pytest.mark.parametrize("sign", ("", "-"))
def test_a_fee_given_back_does_not_hide_that_the_balance_is_the_credit_left(sign):
    other = "" if sign else "-"
    rows = [(f"{sign}100.00", "超市", "消费", "8900.00"), (f"{sign}50.00", "超市", "消费", "8850.00"), (f"{other}3.00", "手续费返还", "调整", "8853.00"),
            (f"{sign}20.00", "超市", "消费", "8833.00"), (f"{other}30.00", "", "还款", "8863.00"), (f"{sign}13.00", "超市", "", "8850.00")]
    cells = [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *row] for day, row in enumerate(rows, 1)]
    head = [*TITLED, "交易类型", "余额"]
    found = titled(head, cells, reading=31)
    assert found == [("out", True), ("out", False), ("in", False), ("out", False), ("in", False), ("out", False)]
    for newest in (False, True):
        found = titled(head, cells, newest=newest, bases=["source_amount_sign"] + ["source_card_action"] * 5)
        assert found == [("out", False), ("out", True), ("in", False), ("out", False), ("in", False), ("out", False)]


def test_balances_too_few_to_tell_the_credit_left_leave_no_bill_silent():
    rows = [("100.00", "超市", "消费", "8900.00"), ("50.00", "超市", "", "8850.00"), ("20.00", "超市", "消费", "8830.00"), ("13.00", "超市", "", "8817.00")]
    found = titled([*TITLED, "交易类型", "余额"], [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *cells] for day, cells in enumerate(rows, 1)])
    assert all(way for way, _ in found) and sum(asked for _, asked in found) == 1


def test_instalments_taken_off_a_bill_do_not_turn_its_balances():
    rows = [("100.00", "超市", "1100.00"), ("-500.00", "还款", "600.00"), ("50.00", "加油", "650.00"), ("1200.00", "商场", "1850.00"),
            ("-1200.00", "消费分期", "650.00"), ("800.00", "家电", "1450.00"), ("-800.00", "消费分期", "650.00"), ("30.00", "餐饮", "680.00")]
    cells = [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *row] for day, row in enumerate(rows, 1)]
    found = titled([*TITLED, "余额"], cells, reading=31)
    assert [way for way, _ in found] == ["out", "in", "out", "out", "in", "out", "in", "out"]
    assert sum(asked for _, asked in found) == 1
    # Both falls contradict their own summaries, independently. Removing
    # just the second clue leaves the 1,200.00 conflict on its original row.
    ways = ["out", "in", "out", "out", "in", "out", "in", "out"]
    for word, conflicts in (("消费分期", {4, 6}), ("商户", {4})):
        cells[6][4] = word
        found = titled([*TITLED, "余额"], cells, bases=["source_amount_sign"] + ["source_running_balance"] * 7)
        assert found == [(way, i in conflicts) for i, way in enumerate(ways)]


def test_one_word_that_the_balances_deny_asks_about_the_bill():
    rows = [("-100.00", "超市", "8900.00"), ("-50.00", "加油站", "8850.00"), ("150.00", "还款", "9000.00"), ("-20.00", "餐饮", "8980.00")]
    found = titled([*TITLED, "余额"], [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *cells] for day, cells in enumerate(rows, 1)])
    assert all(way for way, _ in found) and sum(asked for _, asked in found) == 1


def test_an_instalment_does_not_hide_that_a_bill_writes_purchases_with_a_minus_beside_the_credit_left():
    rows = [("-100.00", "消费", "8900.00"), ("-50.00", "消费", "8850.00"), ("-1200.00", "消费", "7650.00"), ("1200.00", "账单分期", "8850.00"),
            ("-20.00", "消费", "8830.00"), ("500.00", "还款", "9330.00"), ("-30.00", "消费", "9300.00")]
    found = titled([*TITLED, "余额"], [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *cells] for day, cells in enumerate(rows, 1)])
    assert [way for way, _ in found] == ["out", "out", "out", "in", "out", "in", "out"] and any(asked for _, asked in found)


def test_an_instalment_charge_given_back_is_received():
    rows = [("100.00", "超市"), ("50.00", "加油"), ("-20.00", "分期手续费减免"), ("-90.00", "还款"), ("30.00", "餐饮")]
    found = titled(TITLED, [[f"2024-01-0{day} 10:00:00", CARD, SHOP, *cells] for day, cells in enumerate(rows, 1)])
    assert [way for way, _ in found] == ["out", "out", "in", "in", "out"] and sum(asked for _, asked in found) == 1
    from app import table_amount_sign
    assert table_amount_sign.action("分期付款第2/12期 手续费减免") == "out"
