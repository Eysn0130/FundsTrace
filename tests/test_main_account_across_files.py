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


MAINS = "6200110000000000001", "6200110000000000002"
FORMS = {"nothing": (), "number": ("交易流水号",), "balance": ("账户余额",), "both": ("交易流水号", "账户余额")}


def under(name, main, *, told=(), days=(1, 2, 3), at="09:30:05", holder="虚构本方", text="", sub=SUB, batch="", bank=""):
    """Payments of one 账号 under one 主账号."""
    lines = [",".join(["主账号", "账号", "本方户名", "交易时间", "借贷标志", "交易金额", "对方账号", "对方户名", "摘要", *told, *(["批次号"] if batch else []), *(["本方开户行"] if bank else [])])]
    for day in days:
        more = {"交易流水号": f"PL2030{day:02d}7919{day:03d}", "账户余额": f"{9000 + sum(700 + 11 * n for n in range(1, day + 1))}.25"}
        lines.append(",".join([main, sub, holder, f"2024-03-{day:02d} {at}".strip(), "贷", f"{700 + 11 * day}.25", OTHER, "虚构甲", text, *map(more.get, told), *([batch] if batch else []), *([bank] if bank else [])]))
    return name, ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("turn", [1, -1])
@pytest.mark.parametrize("told, flows, asked", [("nothing", 6, 3), ("number", 3, 0), ("balance", 3, 0), ("both", 3, 0)])
def test_one_account_under_two_main_accounts_joins_only_what_is_proved(client, make_case, told, flows, asked, turn):
    files = [under(f"{main}.csv", main, told=FORMS[told]) for main in MAINS][::turn]
    assert case_of(client, make_case, *files)[1:] == (flows, asked)


def test_the_same_main_account_changes_nothing(client, make_case):
    assert case_of(client, make_case, under("a.csv", MAINS[0]), under("b.csv", MAINS[0], days=(1, 2, 3, 4)))[1:] == (4, 0)


@pytest.mark.parametrize("told", ["nothing", "number", "balance", "both"])
def test_two_holders_under_two_main_accounts_are_never_joined_in_silence(client, make_case, told):
    files = [under("a.csv", MAINS[0], told=FORMS[told]), under("b.csv", MAINS[1], told=FORMS[told], holder="合成丙丁")]
    assert case_of(client, make_case, *files)[1:] == (6, 3)


def test_a_batch_number_proves_nothing_under_two_main_accounts(client, make_case):
    files = [under(f"{main}.csv", main, batch="B20240301") for main in MAINS]
    assert case_of(client, make_case, *files)[1:] == (6, 3)


def test_a_short_account_under_two_main_accounts_is_never_joined(client, make_case):
    """00001 is the first sub-account of either customer: the rows wait, as in one file."""
    files = [under(f"{main}.csv", main, sub="00001") for main in MAINS]
    assert case_of(client, make_case, *files)[1] == 0


def test_a_second_page_that_leaves_the_account_blank_is_asked(client, make_case):
    """The same payments once under 账号 and once, further down the sheet, under 主账号 alone."""
    name, first = under("a.csv", MAINS[0], told=FORMS["both"])
    lines = under("b.csv", MAINS[0], told=FORMS["both"], sub="", days=(2, 3, 4))[1].decode().splitlines(True)
    _, flows, asked = case_of(client, make_case, (name, first + "".join(lines).encode()))
    assert flows in (4, 6) and (flows == 4 or asked >= 2)


@pytest.mark.parametrize("banks, flows, asked", [(("虚构甲银行", "虚构乙银行城东支行"), 6, 3), (("虚构甲银行", "虚构甲银行城东支行"), 3, 0), (("虚构甲银行城西支行", "虚构甲银行城东支行"), 3, 0)])
def test_one_number_at_two_banks_is_two_accounts(client, make_case, banks, flows, asked):
    files = [under(f"{main}.csv", main, told=FORMS["both"], bank=bank) for main, bank in zip(MAINS, banks)]
    assert case_of(client, make_case, *files)[1:] == (flows, asked)
