"""A line that writes only a balance is no payment where the payments beside it prove it; any other asks. Synthetic tables."""
import io
import random

import pytest

from app import table_import
from app.table_amount_sign import QUESTION

OWN, OTHER, PEER = "6222000000000018", "6222000000000117", "6222000000000026"
HEAD = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "对方账号", "对方户名", "摘要"]


def payments(own=OWN, start=100, count=6):
    return [[f"2026-03-0{at + 1} 10:00:0{at}", own, "出", "10.00", f"{start - 10 * (at + 1)}.00", PEER, "合成甲", "货款"] for at in range(count)]


def line(balance, word="", day="", own="", at=7):
    cells = [day, own, "", "", balance, "", "", ""]
    cells[at] = word or cells[at]
    return cells


def parse(rows, head=HEAD):
    plan = table_import.parse(io.BytesIO(("\n".join(",".join(row) for row in [head, *rows]) + "\n").encode()), suffix=".csv",
                              _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    return {int(record["source_row"]): (record["disposition"], record["reason_code"], QUESTION in record["details"]) for record in plan["records"]}


def put(at, *lines, rows=None):
    rows = rows or payments()
    return [*rows[:at], *lines, *rows[at:]]


NO_PAYMENT, ASKS = ("non_transaction", "footer_note", False), ("unresolved", "balance_line_pending", True)


@pytest.mark.parametrize("word", ["承前余额", "期初余额", "上页余额", "承前页", "余额结转"])
@pytest.mark.parametrize("turned", [False, True])
def test_an_opening_line_closes(word, turned):
    for day in ("", "2026-03-01"):
        rows = put(0, line("100.00", word, day))
        found = parse(rows[::-1] if turned else rows)
        assert found.pop(8 if turned else 2) == NO_PAYMENT and {item[0] for item in found.values()} == {"accepted"}


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("at,balance,word", [(6, "40.00", "期末余额"), (6, "40.00", ""), (3, "70.00", "本页余额"), (3, "70.00", "")])
def test_a_line_that_repeats_the_balance_of_the_payment_before_closes(at, balance, word, turned):
    rows = put(at, line(balance, word))
    found = parse(rows[::-1] if turned else rows)
    assert sorted(item for item in found.values() if item[0] != "accepted") == [NO_PAYMENT] and len(found) == 7


def test_the_word_may_stand_in_another_column_and_two_lines_meet_at_a_page_break():
    for at in (0, 6):
        assert parse(put(0, line("100.00", "承前余额", at=at)))[2] == NO_PAYMENT
    found = parse(put(3, line("70.00", "过次页"), HEAD, line("70.00", "承前页")))
    assert found[5] == found[7] == NO_PAYMENT and sum(item[0] == "accepted" for item in found.values()) == 6


@pytest.mark.parametrize("rows", [
    put(3, line("65.00", "本页余额")), put(0, line("105.00", "承前余额")), put(6, line("45.00", "期末余额")),  # Another balance: a payment may be missing.
    put(0, line("100.00")),  # The first payment without its amount looks the same.
    put(6, line("40.00", "漏打一笔")), put(3, line("70.00", "漏打一笔")),  # Other words.
    put(1, line("90.00", "期末余额"), rows=payments(count=1)),  # One payment does not show how the balances run.
    [*payments(), line("40.00", "本页余额"), *payments(OTHER, 500)],  # Whose it is cannot be told.
], ids=["mid", "first", "last", "no word", "words", "words between", "one payment", "two books"])
def test_any_other_asks(rows):
    assert [item for item in parse(rows).values() if item[0] != "accepted"] == [ASKS]


@pytest.mark.parametrize("word", ["", "工资"])
def test_a_timed_row_that_names_no_balance_is_a_payment_without_its_amount(word):
    for rows in (put(0, line("100.00", word, "2026-03-01", OWN)), put(3, line("65.00", word, "2026-03-04 09:00:00", OWN))):
        assert [item[:2] for item in parse(rows).values() if item[0] != "accepted"] == [("unresolved", "missing_amount")]


def test_a_line_that_says_whose_it_is_closes_between_two_books():
    found = parse([*payments(), line("40.00", "期末余额", own=OWN), line("500.00", "期初余额", own=OTHER), *payments(OTHER, 500)])
    assert found[8] == found[9] == NO_PAYMENT and sum(item[0] == "accepted" for item in found.values()) == 12


def test_a_line_with_an_amount_a_flag_a_party_or_no_neighbour_with_a_balance_is_no_such_line():
    for column, text in ((3, "100.00"), (3, "0.00"), (2, "进"), (5, PEER), (6, "合成甲")):
        cells = line("100.00", "承前余额", "2026-03-01")
        cells[column] = text
        assert parse(put(0, cells))[2] != NO_PAYMENT, column
    rows = payments()
    for row in rows:
        row[4] = ""
    assert parse(put(0, line("100.00", "承前余额"), rows=rows))[2] == ASKS


def test_a_payment_that_lost_its_amount_never_closes():
    for seed in range(150):
        pick, left, rows = random.Random(seed), 100000, []
        split, clock = pick.random() < .5, pick.random() < .5
        for at in range(pick.randint(2, 8)):
            out, amount = pick.random() < .5, pick.choice((10, 10, 20, pick.randint(1, 999)))
            left += -amount if out else amount
            sides = (f"{amount}.00" if out else "", "" if out else f"{amount}.00") if split else ("出" if out else "进", f"{amount}.00")
            rows.append([f"2026-03-0{at + 1}" + (" 09:10:11" if clock else ""), OWN, *sides, f"{left}.00", PEER, "合成甲", "货款"])
        lost = pick.randrange(len(rows))
        rows[lost][2:4], rows[lost][5:] = ["", ""], ["", "", pick.choice(("", "", "货款", "工资"))]
        if pick.random() < .5:
            rows[lost][0] = ""
        turned = pick.random() < .5
        rows, lost = (rows[::-1], len(rows) - 1 - lost) if turned else (rows, lost)
        try:
            found = parse(rows, [*HEAD[:2], *(("支出金额", "收入金额") if split else HEAD[2:4]), *HEAD[4:]])
        except table_import.TableImportError:
            continue
        assert found[lost + 2][0] == "unresolved", (seed, rows, lost)


def test_two_lost_payments_that_cancel_each_other_do_not_close_the_second():
    rows = payments()
    rows[2:2] = [line("85.00"), line("80.00")]
    assert [item[0] for item in parse(rows).values()].count("unresolved") == 2
