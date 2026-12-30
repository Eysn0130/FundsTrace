"""An account and its own card in one column, one balance across both (review of 2026-12-29): the rows count, and the table asks once."""
import csv
import io
import json

import pytest

from app import account_keys, table_import

ACCOUNT, OTHER = "1100000000000000011", "6000990000000000011"
CARD = next(number for tail in range(10) if account_keys.luhn(number := f"622200000000001{tail:01d}") )
SECOND = next(number for tail in range(10) if account_keys.luhn(number := f"622200000000099{tail:01d}"))


def read(heading, numbers, party=True):
    stands, lines = 5000, [["交易时间", heading, "收付标志", "交易金额", "账户余额", *(["对方账号"] * party)]]
    for n, number in enumerate(numbers):
        amount = 100 + 7 * n
        stands += amount if n % 3 else -amount
        lines.append([f"2026-05-{n + 1:02d} 09:30:0{n}", number, "进" if n % 3 else "出", f"{amount}.00", f"{stands}.00", *([OTHER] * party)])
    out = io.StringIO()
    csv.writer(out).writerows(lines)
    plan = table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    asked = [question for record in plan["records"] if (raw := record["details"].get("amount_sign_question")) and (question := json.loads(raw))["field"] == "account"]
    return [row["self_account"] for row in plan["rows"]], asked


PAIR = [ACCOUNT, CARD, ACCOUNT, CARD, CARD, ACCOUNT, CARD, ACCOUNT]


@pytest.mark.parametrize("party", [True, False])
def test_an_account_beside_its_card_counts_and_asks_once(party):
    owns, asked = read("账号", PAIR, party)
    assert owns == PAIR and [question["reason"] for question in asked] == [table_import.OWN_PAIR_REASON]
    assert set(asked[0]["candidates"]) == {"statement", "dealings"}


def test_a_heading_that_says_whose_the_numbers_are_asks_nothing():
    assert read("本方账号", PAIR) == (PAIR, [])


@pytest.mark.parametrize("numbers", [
    [CARD, SECOND, CARD, SECOND, CARD, SECOND, CARD, SECOND],                      # two cards
    [ACCOUNT, CARD, ACCOUNT, SECOND, CARD, ACCOUNT, SECOND, CARD]])                # an account and two cards
def test_a_few_numbers_that_take_turns_count_and_ask_once(numbers):
    owns, asked = read("账号", numbers)
    assert owns == numbers and len(asked) == 1


def test_numbers_that_change_from_row_to_row_wait_as_before():
    assert read("账号", [f"62009900000001{n:05d}" for n in range(8)])[0] == []
