"""One 主账号 behind two 账号 in different files: the payment that stands under both numbers counts twice, and is asked (2026-12-29).

Read by hand, synthetic rows only, through preview, commit, totals and the questions of the case."""
import json

import pytest

from app import account_identity, db
from app.same_side_pairs import undecided_count
from test_cross_source_support import register

MAIN, SUB, OTHER = "6200990000000000001", "6200990000000000777", "6000990000000000011"


def table(name, rows, columns, *, number=True, balance=True):
    """``rows``: (day, direction, amount, balance, 账号); ``columns``: which own numbers the file writes."""
    heads = [*columns, "本方户名", "交易时间", "借贷标志", "交易金额", *(["账户余额"] if balance else []), "对方账号", "对方户名", *(["交易流水号"] if number else [])]
    lines = [",".join(heads)]
    for day, way, amount, left, own in rows:
        lines.append(",".join([*({"主账号": MAIN, "账号": own}[column] for column in columns), "虚构本方", f"2024-03-{day:02d} 09:30:05", way, amount,
                               *([left] if balance else []), OTHER, "虚构甲", *([f"PL2030{day:02d}7919{day:03d}"] if number else [])]))
    return name, ("\n".join(lines) + "\n").encode()


def rows(first, count, odd=()):
    return [(day, "贷", f"{700 + 11 * day}.25", f"{9000 + sum(700 + 11 * n for n in range(1, day + 1))}.25", SUB if day in odd else MAIN)
            for day in range(first, first + count)]


def case_of(client, make_case, *files):
    case = make_case()
    for file in files:
        register(client, case, file)
    account_identity.ensure_all()
    assert account_identity.wait_idle(60) and account_identity.unread(int(case)) is None
    return case, client.get(f"/api/v1/cases/{case}/stats").json()["flows"], undecided_count(case)


@pytest.mark.parametrize("columns", [("主账号",), ("账号",), ("主账号", "账号")], ids="+".join)
@pytest.mark.parametrize("told", [(True, True), (True, False), (False, True)], ids=["number and balance", "number", "balance"])
def test_a_payment_under_the_account_and_under_its_main_account_is_asked(client, make_case, columns, told):
    files = [table("a.csv", rows(1, 8, odd=(5,)), ("主账号", "账号"), number=told[0], balance=told[1]), table("b.csv", rows(3, 9), columns, number=told[0], balance=told[1])]
    case, flows, asked = case_of(client, make_case, *files)
    assert (flows, asked) == (12, 1)


def test_what_two_payments_of_one_customer_have_apart_is_not_asked(client, make_case):
    """A payment between the two accounts of one 主账号 goes out of one and into the other; another number, sum or day is another payment."""
    file = lambda turn, day, way, amount: table(f"{turn}.csv", [*rows(20, 3), (day, way, amount, "", SUB if turn == "a" else MAIN)],
                                                ("主账号", "账号") if turn == "a" else ("主账号",), balance=False)
    for turn, (day, way, amount) in enumerate(((5, "借", "755.25"), (5, "贷", "755.26"), (6, "贷", "755.25"))):
        _, flows, asked = case_of(client, lambda: make_case(f"Synthetic {turn}"), file("a", 5, "贷", "755.25"), file("b", day, way, amount))
        assert (flows, asked) == (5, 0), (day, way, amount)
