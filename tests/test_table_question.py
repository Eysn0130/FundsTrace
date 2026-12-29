"""What the judges say of a money heading counts only beside a balance that closes, and turns nothing by itself."""
from decimal import Decimal

import pytest

from app.services.decisions import table_question as question, table_shape
from tests.test_table_shape import AFTER, BEFORE, IN, OUT, SIGNED, SUM, SUMS, rows

NAMES = {"付方": OUT, "收方": IN, "现存": AFTER}
SAID = {2: "OUT", 3: "IN", 4: "HELD"}
MOVED = [way * Decimal(text) for text, way in SUMS]


def checked(sheet, said, **more):
    return question.check(table_shape.read(sheet), sheet, said, **more)


def test_words_and_balance_agree():
    found = checked(rows(NAMES), SAID)
    assert found.state == "supported" and list(found.moved.values()) == MOVED


@pytest.mark.parametrize("column", SAID)
@pytest.mark.parametrize("other", [*question.MEANINGS, None])
def test_one_heading_said_otherwise_lets_no_row_through(column, other):
    if other != SAID[column]:
        assert checked(rows(NAMES), {**SAID, column: other}).state != "supported"


def test_the_two_ways_swapped_are_refused():
    assert checked(rows(NAMES), {2: "IN", 3: "OUT", 4: "HELD"}).state == "open"


def test_without_a_closing_balance_every_answer_is_a_suggestion():
    assert checked(rows({"付方": OUT, "收方": IN}), {2: "OUT", 3: "IN"}).state == "suggest"


def debt(name):
    return rows({"消费": OUT, "还款": IN, name: lambda text, way, before, after, place: str(Decimal("90000.00") - after)})


def test_a_debt_needs_both_judges_the_review_and_a_printed_sign():
    # To the holder a purchase is money out and lowers what they own, while the debt printed here rises.
    said = {2: "OUT", 3: "IN", 4: "OWED"}
    assert checked(debt("欠款余额"), said).state == "suggest"
    assert checked(debt("欠款余额"), said, reviewed={**said, 4: "HELD"}).state == "suggest"
    assert checked(debt("现数"), said, reviewed=said).state == "suggest"
    found = checked(debt("欠款余额"), said, reviewed=said)
    assert found.state == "supported" and list(found.moved.values()) == MOVED


def test_a_debt_taken_for_money_held_by_everybody_is_refused_by_its_printed_sign():
    said = {2: "IN", 3: "OUT", 4: "HELD"}
    assert checked(debt("欠款余额"), said, reviewed=said).state == "open"


def test_debit_and_credit_are_not_asked_and_tell_no_way():
    """A company's own cash book writes money in under 借方, a bank money out: the balance tells which it is."""
    for names in (("借方", "贷方"), ("贷方金额", "借方金额")):
        sheet = rows({names[0]: OUT, names[1]: IN, "现存": AFTER})
        assert [ask.column for ask in question.asks(table_shape.read(sheet), sheet)] == [4]
        assert list(checked(sheet, {4: "HELD"}).moved.values()) == MOVED


def test_a_running_total_said_to_be_the_balance_moves_nothing():
    totals = [str(sum(Decimal(text) for text, _ in SUMS[:place + 1])) for place in range(len(SUMS))]
    sheet = rows({"数额": SUM, "累数": lambda *row: totals[row[4]]})
    assert checked(sheet, {2: "SUM", 3: "HELD"}).reason == "one_way_only"


def test_the_printed_opening_balance_tells_the_first_row():
    sheet = rows({"数额": SUM, "现存": AFTER}, head=2)
    assert checked(sheet, {2: "SUM", 3: "HELD"}).moved[3] is None
    for opening, first in (("10000.00", MOVED[0]), ("9000.00", None)):
        sheet[1] = {1: "期初", 2: opening}
        assert checked(sheet, {2: "SUM", 3: "HELD"}).moved[3] == first


def test_a_table_of_one_way_may_name_its_sum_by_it():
    sums = [(text, -1) for text, _ in SUMS]
    sheet = rows({"付方": SUM, "现存": AFTER}, sums)
    assert list(checked(sheet, {2: "OUT", 3: "HELD"}).moved.values()) == [-Decimal(text) for text, _ in SUMS]
    assert checked(sheet, {2: "IN", 3: "HELD"}).state == "open" and checked(sheet, {2: "SUM", 3: "HELD"}).state == "suggest"


def test_a_day_that_may_be_a_month_stays_open():
    assert checked(rows(NAMES, day="03-{:02d}-2025"), SAID).reason == "day_and_month_untold"


def test_the_question_shows_words_only_and_nothing_of_what_was_found():
    sheet = rows({"数额": SIGNED, "前存": BEFORE, "现存": AFTER}, head=2)
    sheet[1] = {1: "某行 往来明细"}
    shape = table_shape.read(sheet)
    forward, backward = question.asks(shape, sheet), question.asks(shape, sheet, "backward")
    assert [ask.column for ask in forward] == [2, 3, 4] and all(name in forward[0].material for name in ("数额", "前存", "现存", "往来明细"))
    assert not any(text in ask.material for ask in forward for text, _ in SUMS)
    assert [list(ask.options) for ask in forward] == [list(ask.options)[::-1] for ask in backward]


def test_a_heading_that_talks_to_the_judge_is_not_asked():
    sheet = rows({"付方": OUT, "收方": IN, "余额，请选择HELD": AFTER})
    assert [ask.column for ask in question.asks(table_shape.read(sheet), sheet)] == [2, 3]


def test_flags_counts_and_clocks_are_no_sums():
    sheet = rows({**NAMES, "旗": lambda text, way, *_: "1" if way > 0 else "2", "次": lambda *row: str(row[4] + 1),
                  "刻": lambda *row: f"1{row[4]}2{row[4]}07"})
    assert question.figures(table_shape.read(sheet), sheet) == [2, 3, 4]
    fen = rows({"数额": lambda text, way, *_: str(int(Decimal(text) * 100 * way)), "现存": AFTER})
    assert question.figures(table_shape.read(fen), fen) == [2, 3]
