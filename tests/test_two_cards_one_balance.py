"""One account with two cards, every payment printed under both, without a transaction number (rulings of 2026-12-26).

One ledger cannot leave the same balance after two payments of an amount above zero unless as much came in between.
Beside one complete own account, second, amount and side the balance therefore proves one payment where both rows write
one other party, or another number of their own; what refutes it, or leaves it open, counts both rows and asks.
The expected counts are those of the literal rows below.
"""
from decimal import Decimal

import pytest

from test_repeats_in_every_archive import A, CARRIERS, bring, carried, decoders, outcome, rows  # noqa: F401

CARDS = "6217000000000107", "6217000000000115"
FIRST = {"交易卡号": CARDS[0], "交易网点名称": "合成一行", "交易类型": "转账", "摘要说明": "货款"}
# How the second print differs beside its card.
DIFFERS = {"card": {}, "branch": {"交易网点名称": "合成二行"}, "blank type": {"交易网点名称": "合成二行", "交易类型": ""},
           "damaged text": {"摘要说明": "货\ufffd"}, "blank text": {"摘要说明": "", "交易网点名称": ""}}
LOGGED = {"日志号": "L20267731", "凭证号": "4455"}


def pair(row, second=DIFFERS["blank type"], first=None):
    return [{**row, **FIRST, **(first or {})}, {**row, **FIRST, "交易卡号": CARDS[1], **second}]


def printed(count, **changed):
    """The first payments, without a transaction number."""
    return rows(1, count, **{"交易流水号": "", **changed})


def counted(client, database, make_case, *files, name="SYN two cards"):
    case = make_case(name)
    for turn, (suffix, found) in enumerate(files):
        bring(client, case, suffix, carried(suffix, found, f"流水{turn}"), f"流水{turn}")
    result, records = outcome(client, database, case)
    assert not [record for record in records if record[0] == "unresolved"], records
    return result["flows"], result["total"], result["questions"]


@pytest.mark.parametrize("differs", DIFFERS)
@pytest.mark.parametrize("numbers", [{}, LOGGED], ids=["no number", "log number"])
@pytest.mark.parametrize("count", [1, 6])
def test_a_payment_printed_under_both_cards_counts_once(client, database, make_case, differs, numbers, count):
    prints = [print_ for row in printed(count, **numbers) for print_ in pair(row, DIFFERS[differs])]
    total = Decimal(sum(range(1, count + 1)))
    for turn, order in enumerate((prints, prints[::-1], prints[::2] + prints[1::2])):
        assert counted(client, database, make_case, (".csv", order), name=f"SYN {turn}") == (count, total, 0), turn


@pytest.mark.parametrize("carrier", CARRIERS)
def test_every_carrier_and_every_order_of_two_files_tell_it_alike(client, database, make_case, decoders, carrier):  # noqa: F811
    one, other = zip(*(pair(row) for row in printed(3)))
    both = [*one, *other]
    assert counted(client, database, make_case, (carrier, both), name="SYN one file") == (3, Decimal(6), 0)
    assert counted(client, database, make_case, (carrier, one), (".csv", other), name="SYN first") == (3, Decimal(6), 0)
    assert counted(client, database, make_case, (".csv", other), (carrier, one), name="SYN second") == (3, Decimal(6), 0)
    assert counted(client, database, make_case, (carrier, both), (".csv", both), name="SYN again") == (3, Decimal(6), 0)
    assert counted(client, database, make_case, (".csv", other), (carrier, both), name="SYN part first") == (3, Decimal(6), 0)


@pytest.mark.parametrize("one,second", [
    ({"交易流水号": "20260101000031"}, {"交易流水号": ""}), ({"交易流水号": ""}, {"交易流水号": "20260101000031"})])
def test_a_number_only_one_print_writes_changes_nothing(client, database, make_case, one, second):
    prints = pair(printed(1)[0], {**DIFFERS["blank type"], **second}, one)
    assert counted(client, database, make_case, (".csv", prints)) == (1, Decimal(1), 0)


TWO = {
    # The yearly fee of each card, booked in one second beside one closing balance.
    "no counterparty": ({"交易对手账卡号": "", "对手户名": ""}, {}, 1),
    "another counterparty": ({}, {"交易对手账卡号": "6222000000000042", "对手户名": "合成丙"}, 0),
    "a counterparty one print leaves out": ({}, {"交易对手账卡号": "", "对手户名": ""}, 1),
    "another log number": ({"日志号": "L20267731"}, {"日志号": "L20267732"}, None),
    "the day alone": ({"交易时间": "2026-01-01"}, {}, 1),
    # Exactly midnight mostly means that the time is not known (ruling of 2026-12-26).
    "midnight": ({"交易时间": "2026-01-01 00:00:00"}, {}, 1),
    "a blank balance": ({"交易余额": ""}, {}, 1),
    "a balance of zero": ({"交易余额": "0.00"}, {}, 1),
    "two balances": ({}, {"交易余额": "998.00"}, 0),
}


@pytest.mark.parametrize("why", TWO)
@pytest.mark.parametrize("differs", ["card", "blank type"])
def test_what_the_balance_does_not_prove_counts_both(client, database, make_case, why, differs):
    changed, second, questions = TWO[why]
    prints = pair(printed(1, **changed)[0], {**DIFFERS[differs], **second})
    for turn, order in enumerate((prints, prints[::-1])):
        flows, total, asked = counted(client, database, make_case, (".csv", order), name=f"SYN {turn}")
        assert (flows, total) == (2, Decimal(2))
        assert questions is None or asked == questions, order


@pytest.mark.parametrize("differs", ["card", "blank type"])
def test_a_balance_that_came_back_within_the_second_proves_nothing(client, database, make_case, differs):
    """Out 30, in 10, in 20, out 30 within one second: both payments leave 970."""
    at = {"交易时间": "2026-01-05 10:00:07", "交易流水号": ""}
    first, again = pair(rows(1, 1, **at, 交易金额="30.00", 交易余额="970.00")[0], DIFFERS[differs])
    back = [rows(1, 1, **at, **FIRST, 收付标志="进", 交易金额=amount, 交易余额=left)[0] for amount, left in (("10.00", "980.00"), ("20.00", "1000.00"))]
    flows, total, asked = counted(client, database, make_case, (".csv", [first, *back, again]))
    assert (flows, total, asked) == (4, Decimal(90), 1)


def test_cards_that_keep_a_balance_each_paid_twice(client, database, make_case):
    def line(card, day, amount, left, **changed):
        return rows(1, 1, **{**FIRST, "交易卡号": card, "交易流水号": "", "交易时间": f"2026-01-{day:02d} 09:00:0{day}", "交易金额": amount, "交易余额": left, **changed})[0]
    books = [line(CARDS[0], 1, "100.00", "500.00", 收付标志="进"), line(CARDS[0], 3, "30.00", "470.00"),
             line(CARDS[1], 2, "70.00", "500.00"), line(CARDS[1], 3, "30.00", "470.00")]
    flows, total, _ = counted(client, database, make_case, (".csv", books))
    assert (flows, total) == (4, Decimal(230))


@pytest.mark.parametrize("clock", ["00:00:00", "10:00:07"])
@pytest.mark.parametrize("second", [{}, {"摘要说明": "另一句话"}, {"交易网点名称": "合成二行"}, {"交易类型": ""}], ids=["alike", "text", "branch", "type"])
@pytest.mark.parametrize("left", ["0.00", "970.00"])
def test_rows_of_one_table_that_nothing_tells_apart_never_count_twice_in_silence(client, database, make_case, clock, second, left):
    """Two rows of one card without a number, in a second that holds seven other payments (a real table, midnight)."""
    at = {**FIRST, "交易卡号": A, "交易流水号": "", "交易时间": f"2026-01-20 {clock}"}
    others = [rows(1, 1, **{**at, "交易金额": f"{n}.00", "交易余额": "0.00"})[0] for n in range(1, 8)]
    row = rows(1, 1, **{**at, "交易金额": "30.00", "交易余额": left})[0]
    flows, total, asked = counted(client, database, make_case, (".csv", [*rows(1, 6), *others[:4], row, {**row, **second}, *others[4:]]))
    assert (flows, total, asked) in ((14, Decimal(79), 0), (15, Decimal(109), 1))
    if clock == "00:00:00" or left == "0.00":
        assert asked == 1


def test_rows_of_two_accounts_are_never_joined_by_a_balance(client, database, make_case):
    prints = pair(printed(1)[0], {"交易账号": A[:-1] + "6"})
    assert counted(client, database, make_case, (".csv", prints))[:2] == (2, Decimal(2))
