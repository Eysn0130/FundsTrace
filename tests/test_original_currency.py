"""F92: a 币种 beside 原币金额 is the currency of 原币金额, not of the row's other amount."""
import csv
import io
import json
from collections import Counter
from decimal import Decimal

import pytest

from app import original_currency, table_import


def ledger(heading="变动金额", *, currency="币种", moved="own", rows=12, balance=True, own="CNY", foreign="USD",
           equal=True, split=False, reverse=False, extra=(), original="原币金额", signed=False):
    """A ledger of ``own`` money: every third row in ``own``, the others converted from ``foreign``."""
    headers = ["交易时间", "本方账号", "对方账号", *([] if signed else ["收付标志"]), original, currency,
               *(["收入金额", "支出金额"] if split else [heading]), *(["余额"] if balance else []), *(h for h, _ in extra)]
    body, total = [], Decimal("90000")
    for i in range(rows):
        amount, same = Decimal(700 + 37 * i), equal and i % 3 == 0
        first = amount if same else Decimal(100 + 11 * i)
        way = 1 if i % 2 else -1
        total += way * (amount if moved == "own" else first)
        cell = f"{way * amount if signed else amount}.00"
        body.append(["2026-01-%02d 10:00:00" % (i + 1), "6222000000000001", f"62280000000000{i:02d}",
                     *([] if signed else ["收" if way > 0 else "付"]), f"{first}.00", own if same else foreign,
                     *(([cell, ""] if way > 0 else ["", cell]) if split else [cell]),
                     *([f"{total}.00"] if balance else []), *(value for _, value in extra)])
    return [headers, *(body[::-1] if reverse else body)]


def read(rows, version=True):
    text = io.StringIO()
    csv.writer(text).writerows(rows)
    return table_import.parse(io.BytesIO(text.getvalue().encode()), suffix=".csv", _source_name="syn.csv",
                              _structure_reading=version, _amount_sign=True)


def flows(plan):
    return [(row["amount"], row["currency"]) for row in plan["rows"]]


def questions(plan):
    return [json.loads(record["details"]["amount_sign_question"]) for record in plan["records"]
            if "amount_sign_question" in record["details"]]


def column(rows, name):
    at = rows[0].index(name)
    return [Decimal(row[at]) for row in rows[1:]]


HEADINGS = ("变动金额", "本次发生额", "出入账金额", "交易金额", "发生额")


@pytest.mark.parametrize("reverse", (False, True))
@pytest.mark.parametrize("heading", HEADINGS)
def test_the_balance_proves_the_amount_and_the_account_currency(heading, reverse):
    rows = ledger(heading, reverse=reverse)
    plan = read(rows)
    assert flows(plan) == [(value, "CNY") for value in column(rows, heading)]
    assert not questions(plan)
    converted = next(row for row in plan["records"] if row["details"].get("source_transaction_currency"))["details"]
    assert converted["source_transaction_currency"] == "USD" and heading in converted["currency_basis"]


@pytest.mark.parametrize("heading", HEADINGS)
def test_the_balance_proves_the_original_amount(heading):
    rows = ledger(heading, moved="original", equal=False)
    plan = read(rows)
    assert flows(plan) == [(value, "USD") for value in column(rows, "原币金额")]
    assert not questions(plan)


@pytest.mark.parametrize("heading", HEADINGS)
def test_without_proof_the_original_amount_counts_and_only_differing_rows_are_asked(heading):
    rows = ledger(heading, balance=False)
    plan = read(rows)
    assert flows(plan) == list(zip(column(rows, "原币金额"), [row[5] for row in rows[1:]]))
    asked = questions(plan)
    assert len(asked) == 8 and {item["field"] for item in asked} == {"currency"}
    assert {cell["heading"] for cell in asked[0]["cells"]} >= {heading, "原币金额", "币种"}


@pytest.mark.parametrize("balance", (False, True))
def test_the_same_figure_in_both_columns_is_one_amount(balance):
    rows = ledger(balance=balance)
    for row in rows[1:]:
        row[4] = row[6]
    plan = read(rows)
    assert flows(plan) == list(zip(column(rows, "变动金额"), [row[5] for row in rows[1:]]))
    assert not questions(plan) and flows(plan) == flows(read(rows, 12))


def test_the_account_currency_is_the_one_its_equal_rows_are_written_in():
    rows = ledger(own="USD", foreign="EUR")
    plan = read(rows)
    assert flows(plan) == [(value, "USD") for value in column(rows, "变动金额")] and not questions(plan)


def test_a_stated_account_currency_is_taken():
    rows = ledger(own="CNY", equal=False, extra=(("账户币种", "HKD"),))
    assert {currency for _, currency in flows(read(rows))} == {"HKD"}


def test_a_contradicted_account_currency_leaves_the_original_amount_and_a_question():
    # Purchases written in CNY that the account booked in another, unnamed currency.
    rows = ledger(foreign="CNY", equal=False)
    plan = read(rows)
    assert flows(plan) == [(value, "CNY") for value in column(rows, "原币金额")] and len(questions(plan)) == 12


@pytest.mark.parametrize("heading", ("人民币金额", "交易金额(人民币)", "交易金额(CNY)"))
def test_a_heading_that_states_its_currency_is_read_in_it(heading):
    rows = ledger(heading, balance=False)
    plan = read(rows)
    assert flows(plan) == [(value, "CNY") for value in column(rows, heading)] and not questions(plan)


def test_income_and_expense_columns_follow_the_same_rule():
    proved, open_ = ledger(split=True), ledger(split=True, balance=False)
    assert {currency for _, currency in flows(read(proved))} == {"CNY"}
    assert flows(read(open_)) == list(zip(column(open_, "原币金额"), [row[5] for row in open_[1:]]))


def test_a_signed_amount_keeps_its_direction():
    rows = ledger(signed=True, balance=False)
    plan = read(rows)
    assert [row["amount"] for row in plan["rows"]] == column(rows, "原币金额")
    assert Counter(row["payer_account"] == "6222000000000001" for row in plan["rows"]) == {True: 6, False: 6}


@pytest.mark.parametrize("rows", (
    ledger("交易金额", currency="交易币种"),
    ledger(original="备注金额"),
))
def test_a_currency_that_names_the_amount_or_has_no_original_beside_it_is_unchanged(rows):
    assert flows(read(rows)) == flows(read(rows, 12))
    assert {currency for _, currency in flows(read(rows))} == {"CNY", "USD"}


def test_a_cny_row_beside_a_foreign_amount_keeps_its_own_amount():
    rows = ledger("交易金额", original="外币金额", foreign="CNY", balance=False)
    assert flows(read(rows)) == [(value, "CNY") for value in column(rows, "交易金额")]


def test_an_earlier_session_reads_as_it_did():
    assert {currency for _, currency in flows(read(ledger(), 12))} == {"CNY", "USD"}


def test_two_columns_that_both_close_prove_nothing():
    rows = [original_currency.Row(Decimal(5), Decimal(7), "USD", Decimal(balance), "")
            for balance in (0, 5, 12, 17, 24, 29, 36)]
    assert original_currency.meanings(rows)[""].kind == original_currency.OPEN


def test_an_earlier_session_still_keeps_columns_to_their_headings():
    # 币种 written - and 无: what version 11 counts, a replay under its number counts.
    rows = [["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "余额"]] + [
        [f"2026-01-0{i + 1}", "6222000000000001", "无" if i % 2 else "62280000000001", "付", "10.00",
         ("-", "无", "人民币")[i % 3], f"{90 - 10 * i}.00"] for i in range(8)]
    assert len(read(rows, 12)["rows"]) == 8 and flows(read(rows, 12)) == flows(read(rows))


def way(plan):
    return [row["payee_account"] == "6222000000000001" for row in plan["rows"]]


@pytest.mark.parametrize("split", (False, True))
def test_the_sign_of_the_original_amount_never_turns_the_direction(split):
    rows = ledger(split=split, balance=False)
    before = way(read(rows))
    for row in rows[1:]:
        row[4] = "-" + row[4]
    plan = read(rows)
    assert way(plan) == before and len(before) == 12
    assert [row["amount"] for row in plan["rows"]] == [-value for value in column(rows, "原币金额")]


def test_an_unsigned_amount_takes_no_direction_from_the_original():
    rows = ledger(signed=True, balance=False)
    for row in rows[1:]:
        row[3], row[5] = ("-" + row[3] if row[5].startswith("-") else row[3]), row[5].lstrip("-")
    assert not read(rows)["rows"]


@pytest.mark.parametrize("cell", ("", "0.00", "--"))
def test_a_blank_original_amount_does_not_give_its_currency_away(cell):
    rows = ledger(balance=False)
    rows[2][4] = cell
    plan = read(rows)
    assert flows(plan)[1] == (Decimal(rows[2][6]), "CNY") and len(questions(plan)) == 8
    proved = ledger()
    proved[2][4] = cell
    assert flows(read(proved))[1] == (Decimal(proved[2][6]), "CNY") and not questions(read(proved))


@pytest.mark.parametrize("cell", ("100.123", "100美元", "见附件"))
def test_an_unread_original_amount_holds_the_row(cell):
    rows = ledger(balance=False)
    rows[2][4] = cell
    held = next(record for record in read(rows)["records"] if record["source_row"] == 3)
    assert held["disposition"] == "unresolved" and "原币金额" in held["details"]["reason"]


def test_an_original_column_nobody_filled_in_leaves_the_table_as_it_was():
    rows = ledger(balance=False)
    for row in rows[1:]:
        row[4] = ""
    assert flows(read(rows)) == flows(read(rows, 12))


def test_the_tail_of_a_stored_number_is_no_difference():
    rows = ledger(balance=False)
    rows[2][4] = "111.00000000000001"
    assert flows(read(rows))[1] == (Decimal("111.00"), "USD")


def test_an_amount_with_more_decimals_is_never_read_in_the_original_currency():
    rows = ledger()
    rows[6][6] = "885.004"
    assert "USD" not in {currency for _, currency in flows(read(rows))}


def test_two_amount_columns_that_say_the_same_are_one():
    rows = ledger("交易金额")
    rows = [[*row, "发生额" if not i else row[6]] for i, row in enumerate(rows)]
    assert {currency for _, currency in flows(read(rows))} == {"CNY"}


def test_the_booked_income_heading_does_not_switch_the_rule_off():
    rows = ledger(split=True)
    rows[0][6:8] = ["入账金额", "出账金额"]
    assert {currency for _, currency in flows(read(rows))} == {"CNY"}


def test_an_account_stated_above_the_table_is_proved_too():
    rows = [[value for at, value in enumerate(row) if at != 1] for row in ledger()]
    rows.insert(0, ["账号：6222000000000001", *[""] * (len(rows[0]) - 1)])
    plan = read(rows)
    assert len(plan["rows"]) == 12 and {currency for _, currency in flows(plan)} == {"CNY"} and not questions(plan)


@pytest.mark.parametrize("balance", (False, True))
def test_one_account_never_speaks_for_another(balance):
    first, second = ledger(rows=28), ledger(rows=6, moved="original", equal=False)
    for row in second[1:]:
        row[1] = "6222000000000002"
        if not balance:
            row[7] = ""
    plan = read(first + second[1:])
    assert flows(plan)[:28] == [(value, "CNY") for value in column(first, "变动金额")]
    assert flows(plan)[28:] == [(value, "USD") for value in column(second, "原币金额")]
    assert len(questions(plan)) == (0 if balance else 6)


@pytest.mark.parametrize("note", ("本账户币种：美元", "以上金额均为美元"))
def test_a_note_of_a_foreign_currency_keeps_cny_from_being_assumed(note):
    rows = ledger(equal=False)
    rows.append([note, *[""] * (len(rows[0]) - 1)])
    assert {currency for _, currency in flows(read(rows))} == {"USD"} and len(questions(read(rows))) == 12


def test_a_format_showing_a_foreign_currency_keeps_cny_from_being_assumed():
    import openpyxl
    book = openpyxl.Workbook()
    for row in ledger(equal=False):
        book.active.append([float(cell) if at in (4, 6, 7) and cell[0].isdigit() else cell for at, cell in enumerate(row)])
        for at in (7, 8):
            book.active.cell(book.active.max_row, at).number_format = '"US$"#,##0.00'
    raw = io.BytesIO()
    book.save(raw)
    plan = table_import.parse(io.BytesIO(raw.getvalue()), suffix=".xlsx", _source_name="syn.xlsx",
                              _structure_reading=True, _amount_sign=True)
    assert "CNY" not in {currency for _, currency in flows(plan)}


def test_a_header_printed_again_goes_on_with_the_same_table():
    rows = ledger()
    rows.insert(11, rows[0])
    assert {currency for _, currency in flows(read(rows))} == {"CNY"} and not questions(read(rows))


def test_the_pages_of_a_table_are_read_once(monkeypatch):
    calls = []
    facts = table_import._OriginalPair.facts
    monkeypatch.setattr(table_import._OriginalPair, "facts", lambda *given: calls.append(1) or facts(*given))
    rows = ledger(rows=28)
    read([rows[0], *(row for page in range(1, 29, 4) for row in (*rows[page:page + 4], rows[0]))])
    assert len(calls) < 28 * 4


def test_a_second_currency_column_is_not_a_way_back():
    rows = [[*row, "币种名称" if not at else {"CNY": "人民币", "USD": "美元"}[row[5]]] for at, row in enumerate(ledger())]
    assert {currency for _, currency in flows(read(rows))} == {"CNY"}


def above(rows, number="6222000000000001"):
    """The ledger with its own account stated above the header instead of in a column."""
    rows = [[value for at, value in enumerate(row) if at != 1] for row in rows]
    return [[f"账号：{number}", *[""] * (len(rows[0]) - 1)], *rows]


@pytest.mark.parametrize("own", ("above", "column"))
@pytest.mark.parametrize("word", ("合计", "本页合计"))
def test_a_total_line_proves_nothing_and_breaks_nothing(own, word):
    rows = above(ledger()) if own == "above" else ledger()
    total = [""] * len(rows[0])
    total[0], total[-4], total[-2] = word, "999.00", "8888.00"
    if own == "column":
        total[1] = "6222000000000001"
    plan = read([*rows[:8], total, *rows[8:], total])
    assert {currency for _, currency in flows(plan)} == {"CNY"} and len(plan["rows"]) == 12 and not questions(plan)


@pytest.mark.parametrize("turned", (False, True))
def test_a_book_under_another_stated_account_speaks_for_itself(turned):
    first, second = above(ledger(rows=28)), above(ledger(rows=6, balance=True), "6222000000000002")
    for row in second[2:]:
        row[-1] = ""
    books = [first, second][::-1 if turned else 1]
    together, alone = flows(read(books[0] + books[1])), flows(read(books[0]))
    assert together[:len(alone)] == alone


@pytest.mark.parametrize("balance", (False, True))
def test_an_amount_beside_its_income_and_expense_columns_is_one(balance):
    rows = ledger("交易金额", balance=balance)
    rows = [[*row, *(("收入金额", "支出金额") if not at else (row[6], "") if row[3] == "收" else ("", row[6]))]
            for at, row in enumerate(rows)]
    plan = read(rows)
    own = {(value, "USD") for value in column(rows, "交易金额")}
    assert len(plan["rows"]) == 12 and not own & set(flows(plan)) and way(plan) == way(read(rows, 12))


def test_what_the_chain_settled_never_replaces_the_original_amount():
    rows = ledger(equal=False)
    rows[6][6] = "885.004"
    assert flows(read(rows))[5] == (Decimal("885.00"), "CNY")
    rows.append(["账户币种：美元", *[""] * (len(rows[0]) - 1)])
    assert flows(read(rows))[5] == (Decimal("155.00"), "USD")


@pytest.mark.parametrize("where", ("equal", "column", "above", "below"))
def test_a_yen_sign_is_not_read_as_cny(where):
    rows = ledger(own="JPY" if where == "equal" else "CNY", equal=where == "equal",
                  extra=(("账户币种", "JPY"),) if where == "column" else ())
    for row in rows[1:]:
        row[6] = "¥" + row[6]
    note = ["账户币种：日元", *[""] * (len(rows[0]) - 1)]
    rows = [note, *rows] if where == "above" else [*rows, note] if where == "below" else rows
    assert "CNY" not in {currency for _, currency in flows(read(rows))}


def test_a_cny_sign_in_the_cell_says_so_without_a_balance():
    rows = ledger(balance=False)
    for row in rows[1:]:
        row[6] = "¥" + row[6]
    assert {currency for _, currency in flows(read(rows))} == {"CNY"} and not questions(read(rows))


def test_more_decimals_in_the_original_amount_take_no_row_away():
    rows = ledger(foreign="CNY")
    for at, row in enumerate(rows[1:]):
        row[4] = row[6].replace(".00", ".0012")
    assert flows(read(rows)) == [(value, "CNY") for value in column(rows, "变动金额")]
    rows = ledger(equal=False)
    for row in rows[1:]:
        row[4] = row[4].replace(".00", ".123")
    assert flows(read(rows)) == [(value, "CNY") for value in column(rows, "变动金额")]


def test_one_charge_in_the_account_currency_leaves_the_proof_of_the_others():
    rows = ledger(rows=28)
    rows[28][4] = str(Decimal(rows[28][6]) - 1)
    assert {currency for _, currency in flows(read(rows))} == {"CNY"} and not questions(read(rows))


def test_a_blank_own_account_is_read_with_the_only_one():
    rows = ledger(equal=False, extra=(("账户币种", "HKD"),))
    whole = flows(read(rows))
    for at in (3, 6, 9):
        rows[at][1] = ""
    assert set(flows(read(rows))) <= set(whole) and {currency for _, currency in flows(read(rows))} == {"HKD"}


def redated(rows, written):
    return [rows[0], *([written % (i + 12), *row[1:]] for i, row in enumerate(rows[1:]))]


@pytest.mark.parametrize("written", ("%02d/03/2026", "%02d/03/2026 10:00:00", "%02d-03-2026", "03/%02d/2026"))
def test_dates_that_the_column_must_order_are_postings_too(written):
    proved, moved, open_ = ledger(), ledger(moved="original", equal=False), ledger(balance=False)
    assert flows(read(redated(proved, written))) == [(value, "CNY") for value in column(proved, "变动金额")]
    assert flows(read(redated(moved, written))) == [(value, "USD") for value in column(moved, "原币金额")]
    plan = read(redated(open_, written))
    assert flows(plan) == list(zip(column(open_, "原币金额"), [row[5] for row in open_[1:]]))
    assert len(questions(plan)) == 8


@pytest.mark.parametrize("step", (2, 3))
def test_a_posting_without_its_date_stays_in_the_balance_chain(step):
    rows = ledger()
    for row in rows[step::step]:
        row[0] = ""
    plan = read(rows)
    kept = [row for row in rows[1:] if row[0]]
    assert flows(plan) == [(Decimal(row[6]), "CNY") for row in kept] and not questions(plan)


OWN, OTHER = "6222000000000001", "6222000000000002"


def two_ended(rows, own=OWN):
    body = [[row[0], *((own, row[2]) if row[3] == "付" else (row[2], own)), *row[4:]] for row in rows[1:]]
    return [["交易时间", "付款账号", "收款账号", *rows[0][4:]], *body]


@pytest.mark.parametrize("title", (f"账号：{OWN}", f"户名：甲 账号：{OWN}", f"账户号码（人民币）：{OWN}"))
def test_a_table_of_payers_and_payees_is_proved_for_the_account_stated_above_it(title):
    rows = two_ended(ledger("交易金额"))
    plan = read([[title, *[""] * 6], *rows])
    assert flows(plan) == [(value, "CNY") for value in column(rows, "交易金额")] and not questions(plan)


@pytest.mark.parametrize("title", (None, f"账号：{OWN}", "账号：6222000000000009", "账号：6222****0001"))
def test_payers_and_payees_of_two_accounts_never_speak_for_each_other(title):
    first, second = two_ended(ledger("交易金额")), two_ended(ledger("交易金额", rows=6, equal=False), OTHER)
    for row in second[1:]:
        row[-1] = ""
    rows = [*first, *second[1:]]
    plan = read([[title, *[""] * 6], *rows] if title else rows)
    assert flows(plan)[-6:] == [(value, "USD") for value in column(second, "原币金额")]
    assert len(questions(plan)) == (6 if title == f"账号：{OWN}" else 14)


@pytest.mark.parametrize("note", ("账户余额：123456789.00", "账户明细打印日期：20260101"))
def test_a_line_that_names_no_account_does_not_part_the_book(note):
    rows = [[f"账号：{OWN}", *[""] * 6], *([row[0], *row[2:]] for row in ledger(rows=13))]
    expected = [(value, "CNY") for value in column(rows[1:], "变动金额")]
    for at in (13, 8):
        rows.insert(at, [note, *[""] * 6])
    assert flows(read(rows)) == expected


def test_a_yuan_sign_beside_a_yen_purchase_is_cny():
    rows = ledger(foreign="JPY", balance=False)
    for row in rows[1:]:
        row[6] = "¥" + row[6]
    plan = read(rows)
    assert flows(plan) == [(Decimal(row[6][1:]), "CNY") for row in rows[1:]]


@pytest.mark.parametrize("word", ("合计", "本页小计", "承前页"))
@pytest.mark.parametrize("at", (0, 2))
def test_an_undated_total_only_hands_its_balance_on(word, at):
    rows = ledger(rows=28, equal=False)
    total = [""] * 8
    total[at], total[4], total[6], total[7] = word, "6000.00", "30000.00", rows[-1][7]
    plan = read([*rows, total])
    assert flows(plan) == [(value, "CNY") for value in column(rows, "变动金额")] and not questions(plan)


@pytest.mark.parametrize("title", ("账户：乙 {}", "账号：人民币 {}", "账号：NRA{}", "账户编号：{}", "账户编号：{}|9000.00"))
def test_every_way_to_state_the_next_account_parts_the_book(title):
    first, second = ledger(), ledger(rows=6, equal=False)
    for row in second[1:]:
        row[-1] = ""
    name, _, amount = title.format(OTHER).partition("|")
    head = [name, "", "", "", "", amount, "90000.00" if amount else ""]
    rows = [[f"账号：{OWN}", *[""] * 6], *([row[0], *row[2:]] for row in first), head,
            *([row[0], *row[2:]] for row in second[1:])]
    plan = read(rows)
    assert flows(plan)[-6:] == [(value, "USD") for value in column(second, "原币金额")]


@pytest.mark.parametrize("title", ("账号为{}", "账号【{}】"))
def test_the_next_account_in_other_words_makes_the_rows_below_wait(title):
    """Which account they belong to is asked (PR 920); before, they counted under the account above."""
    first, second = ledger(), ledger(rows=6, equal=False)
    for row in second[1:]:
        row[-1] = ""
    plan = read([[f"账号：{OWN}", *[""] * 6], *([row[0], *row[2:]] for row in first), [title.format(OTHER), *[""] * 6],
                 *([row[0], *row[2:]] for row in second[1:])])
    assert flows(plan) == [(value, "CNY") for value in column(first, "变动金额")]
    assert Counter(record["reason_code"] for record in plan["records"])["missing_identity"] == 6
    assert [item["field"] for item in questions(plan)] == ["account"]


def test_an_amount_beside_the_next_account_leaves_both_its_sides_to_nobody():
    # By F89 such a line may as well be the total of the rows above it: whose they are is then not told.
    first, second = ledger(), ledger(rows=6, equal=False)
    rows = [[f"账号：{OWN}", *[""] * 6], *([row[0], *row[2:]] for row in first), [f"账号：{OTHER}", "", "", "", "", "9000.00", "90000.00"],
            *([row[0], *row[2:]] for row in second[1:])]
    plan = read(rows)
    assert plan["rows"] == [] and Counter(record["reason_code"] for record in plan["records"])["missing_identity"] == 18
    # Held, never silent: one question for each part.
    assert [item["field"] for item in questions(plan)] == ["account"] * 2


@pytest.mark.parametrize("zone", ("+08:00", "Z", "+0800"))
def test_a_time_with_its_zone_does_not_switch_the_rule_off(zone):
    proved, blank = ledger(), ledger()
    for rows in (proved, blank):
        for row in rows[1:]:
            row[0] = row[0].replace(" ", "T") + zone
    for row in blank[1:]:
        row[-1] = ""
    assert flows(read(proved)) == [(value, "CNY") for value in column(proved, "变动金额")]
    plan = read(blank)
    assert flows(plan) == list(zip(column(blank, "原币金额"), [row[5] for row in blank[1:]]))
    assert len(questions(plan)) == 8


def test_a_yuan_sign_does_not_outweigh_the_balance():
    rows = ledger(foreign="JPY", moved="original", equal=False)
    for row in rows[1:]:
        row[6] = "¥" + row[6]
    assert flows(read(rows)) == [(value, "JPY") for value in column(rows, "原币金额")]


@pytest.mark.parametrize("note", ("账户对账单 2026-01-01至2026-01-31", "账户交易明细 20260101-20260131",
                                  "账户对账单 2026-1-1至2026-1-31",
                                  "如有疑问请联系账户经理13800000000", "账户服务热线 4008888888", "账户合计 12345678.00", "账户对账单 编号2026010112345", "账户客户号 1234567890"))
def test_a_date_a_telephone_or_a_total_is_no_account(note):
    first, second = ledger(), ledger(rows=6, equal=False)
    for row in second[1:]:
        row[-1] = ""
    line = [note, *[""] * 6]
    rows = [[f"账号：{OWN}", *[""] * 6], line, *([row[0], *row[2:]] for row in first),
            [f"账号：{OTHER}", *[""] * 6], line, *([row[0], *row[2:]] for row in second[1:])]
    assert flows(read(rows))[-6:] == [(value, "USD") for value in column(second, "原币金额")]
    # Printed inside one account's book, it does not part the rows from the ones that show its currency.
    book = [[f"账号：{OWN}", *[""] * 6], *([row[0], *row[2:]] for row in ledger(own="HKD", rows=8))]
    for i in (5, 8):
        book[i][3], book[i][4] = "555.00", "USD"
    book.insert(6, line)
    assert {currency for _, currency in flows(read(book))} == {"HKD"}
    ended = two_ended(ledger("交易金额"))
    assert not questions(read([[f"账号：{OWN}", *[""] * 6], line, *ended]))


@pytest.mark.parametrize("title", (None, f"账号：{OWN}"))
def test_a_table_with_the_payers_account_alone_is_read_by_row_too(title):
    first, second = ledger("交易金额"), ledger("交易金额", rows=6, equal=False)
    for row in second[1:]:
        row[1], row[-1] = OTHER, ""
    rows = [["交易时间", "付款账号", "收款人名称", *first[0][3:]], *([*row[:2], "乙", *row[3:]] for row in [*first[1:], *second[1:]])]
    plan = read([[title, *[""] * 7], *rows] if title else rows)
    assert flows(plan)[-6:] == [(value, "USD") for value in column(second, "原币金额")]


def test_an_undated_posting_still_shows_the_account_currency():
    rows = ledger(own="HKD", rows=12)
    for i in (1, 4, 7, 10):
        rows[i][0] = ""
    rows[4][2] = "转至账户6228000000000099"
    plan = read(rows)
    assert {currency for _, currency in flows(plan)} == {"HKD"} and not questions(plan)


@pytest.mark.parametrize("rest", (("户名", "甲", "币种", "人民币", ""), ("开户行", "某银行", "币种", "人民币", ""), ("", "", "人民币", "", "")))
def test_an_account_stated_cell_by_cell_parts_the_book(rest):
    def book(own, second):
        for row in second[1:]:
            row[-1] = ""
        return read([["账号", OWN, *rest], [own[0][0], *own[0][2:]], *([row[0], *row[2:]] for row in own[1:]),
                     ["账号", OTHER, *rest], *([row[0], *row[2:]] for row in second[1:])])
    second = ledger(rows=6, equal=False)
    plan = book(ledger(), second)
    assert flows(plan)[-6:] == [(value, "USD") for value in column(second, "原币金额")] and len(questions(plan)) == 6
    assert "HKD" not in {currency for _, currency in flows(book(ledger(own="HKD"), second))[-6:]}


@pytest.mark.parametrize("original", ("原币数额", "原币额", "原币", "外币数额", "外币"))
def test_other_ways_to_head_the_original_amount_pair_with_the_currency_too(original):
    proved, open_ = ledger(original=original, equal=False), ledger(original=original, equal=False, balance=False)
    assert flows(read(proved)) == [(value, "CNY") for value in column(proved, "变动金额")]
    plan = read(open_)
    assert flows(plan) == [(value, "USD") for value in column(open_, original)] and len(questions(plan)) == 12
    # Version 12 knew the headings of 原币金额 alone.
    assert {currency for _, currency in flows(read(proved, 13))} == {"USD"}


def test_a_bare_original_that_writes_a_currency_name_is_no_amount():
    rows = ledger(original="原币")
    for row in rows[1:]:
        row[4], row[5] = "USD", "CNY"
    plan = read(rows)
    assert flows(plan) == flows(read(rows, 13)) and len(plan["rows"]) == 12 and not questions(plan)


@pytest.mark.parametrize("name, amount", (("原币", "原币金额"), ("外币", "外币金额"), ("原币", "外币金额"), ("原币", "原币数额")))
@pytest.mark.parametrize("balance", (True, False))
def test_a_column_of_currency_names_leaves_the_pair_beside_it_whole(name, amount, balance):
    rows = ledger(original=amount, equal=False, balance=balance, extra=((name, "USD"),))
    plan = read(rows)
    expected = [(value, "CNY") for value in column(rows, "变动金额")] if balance else [
        (value, "USD") for value in column(rows, amount)]
    assert flows(plan) == expected and len(questions(plan)) == (0 if balance else 12)


def measured(unit, amounts, originals, scale, *, balance=True):
    """A ledger whose 金额单位 states the unit of 变动金额, beside 原币金额 in USD."""
    left = Decimal(9000000)
    rows = [["交易时间", "本方账号", "对方账号", "收付标志", "变动金额", "金额单位", "原币金额", "币种", "余额"]]
    for i, (amount, original) in enumerate(zip(amounts, originals)):
        left -= Decimal(amount) * scale
        rows.append([f"2026-03-{i + 1:02d} 09:00:00", "6222000000000001", "6228000000000099", "付", amount, unit, original, "USD",
                     f"{left:.2f}" if balance else ""])
    return rows


ORIGINALS = ("2100", "3500", "4200", "5600", "7000")


@pytest.mark.parametrize("unit, scale, amounts", [
    ("万元", 10000, ("1.5", "2.5", "3", "4", "5")), ("元", 1, ("1.5", "2.5", "3", "4", "5")),
    ("分", Decimal("0.01"), ("150", "250", "300", "400", "500"))])
def test_the_unit_of_the_amount_is_not_the_units_of_the_original_amount(unit, scale, amounts):
    booked = [(Decimal(amount) * scale, "CNY") for amount in amounts]
    assert flows(read(measured(unit, amounts, ORIGINALS, scale))) == booked


@pytest.mark.parametrize("unit, scale", [("万元", 10000), ("分", Decimal("0.01"))])
def test_an_original_amount_whose_unit_nobody_states_waits(unit, scale):
    plan = read(measured(unit, ("1.5", "2.5", "3", "4", "5"), ORIGINALS, scale, balance=False))
    assert plan["rows"] == []


@pytest.mark.parametrize("balance", (True, False))
def test_two_amounts_alike_once_the_unit_is_read_are_one(balance):
    plan = read(measured("万元", ("1.5", "2.5", "3", "4", "5"), ("15000", "25000", "30000", "40000", "50000"), 10000, balance=balance))
    assert flows(plan) == [(Decimal(amount), "USD") for amount in (15000, 25000, 30000, 40000, 50000)]


def test_a_unit_in_a_merged_cell_reads_every_row_below_it():
    import openpyxl

    book = openpyxl.Workbook()
    for i, line in enumerate(measured("万元", ("1.5", "2.5", "3", "4", "5"), ORIGINALS, 10000)):
        book.active.append([None if i > 1 and column == 5 else cell for column, cell in enumerate(line)])
    book.active.merge_cells("F2:F6")
    data = io.BytesIO()
    book.save(data)
    data.seek(0)
    plan = table_import.parse(data, suffix=".xlsx", _source_name="syn.xlsx", _structure_reading=True, _amount_sign=True)
    assert flows(plan) == [(Decimal(amount), "CNY") for amount in (15000, 25000, 30000, 40000, 50000)]


@pytest.mark.parametrize("moved", ("own", "foreign"))
def test_the_basis_names_the_column_the_row_is_booked_by(moved):
    plan = read(ledger(moved=moved, equal=False))
    said = {record["details"]["currency_basis"] for record in plan["records"] if "currency_basis" in record["details"]}
    name = "变动金额" if moved == "own" else "原币金额"
    assert said and all(f"本行按“{name}”计" in text and "“”" not in text for text in said)


def test_a_currency_nobody_can_read_beside_the_original_amount_counts_as_written():
    # Ruling of 2026-12-24 (table-structure-reading-v14): such a row counts, its currency open, one question for each writing.
    rows = ledger(foreign="XYZ", moved="foreign", equal=False)
    plan = read(rows)
    assert flows(plan) == [(value, "XYZ") for value in column(rows, "原币金额")] and len(questions(plan)) == 1
