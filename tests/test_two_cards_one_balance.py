"""One account with two cards, every payment printed under both, without a transaction number (rulings of 2026-12-26).

One ledger cannot leave the same balance after two payments of an amount above zero unless as much came in between.
Beside one complete own account, second, amount and side the balance therefore proves one payment where both rows write
one other party, or another number of their own; what refutes it, or leaves it open, counts both rows and asks.
The expected counts are those of the literal rows below.
"""
import time
from decimal import Decimal

import pytest

from test_repeats_in_every_archive import A, B, CARRIERS, bring, carried, decoders, outcome, rows  # noqa: F401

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


# The balance before the first payment: without it in the same file, nothing tells whether it was paid once.
START = rows(1, 1, 交易卡号=A, 交易时间="2025-12-31 09:00:00", 收付标志="进", 交易金额="100.00", 交易余额="1000.00", 交易流水号="2026010100000000000900")[0]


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
    prints = [START, *(print_ for row in printed(count, **numbers) for print_ in pair(row, DIFFERS[differs]))]
    total = Decimal(100 + sum(range(1, count + 1)))
    for turn, order in enumerate((prints, prints[::-1], prints[::2] + prints[1::2])):
        assert counted(client, database, make_case, (".csv", order), name=f"SYN {turn}") == (count + 1, total, 0), turn


@pytest.mark.parametrize("carrier", CARRIERS)
def test_every_carrier_and_every_order_of_two_files_tell_it_alike(client, database, make_case, decoders, carrier):  # noqa: F811
    one, other = zip(*(pair(row) for row in printed(3)))
    one, other = [START, *one], [START, *other]
    both = [*one, *other[1:]]
    assert counted(client, database, make_case, (carrier, both), name="SYN one file") == (4, Decimal(106), 0)
    assert counted(client, database, make_case, (carrier, one), (".csv", other), name="SYN first") == (4, Decimal(106), 0)
    assert counted(client, database, make_case, (".csv", other), (carrier, one), name="SYN second") == (4, Decimal(106), 0)
    assert counted(client, database, make_case, (carrier, both), (".csv", both), name="SYN again") == (4, Decimal(106), 0)
    assert counted(client, database, make_case, (".csv", other), (carrier, both), name="SYN part first") == (4, Decimal(106), 0)


@pytest.mark.parametrize("one,second", [
    ({"交易流水号": "20260101000031"}, {"交易流水号": ""}), ({"交易流水号": ""}, {"交易流水号": "20260101000031"})])
def test_a_number_only_one_print_writes_changes_nothing(client, database, make_case, one, second):
    prints = [START, *pair(printed(1)[0], {**DIFFERS["blank type"], **second}, one)]
    assert counted(client, database, make_case, (".csv", prints)) == (2, Decimal(101), 0)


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


# The cases of the independent review of 2026-12-26. ``slip`` is one payment of 30 in the second 10:00:07.
C, D = "6222000000000042", "6222000000000059"
OPENING = {"交易时间": "2026-01-04 09:00:00", "收付标志": "进", "交易金额": "100.00", "交易余额": "1000.00", "交易流水号": "2026010100000000000901"}


def slip(card=CARDS[0], amount="30.00", left="970.00", **changed):
    return rows(1, 1, **{**FIRST, "交易卡号": card, "交易流水号": "", "交易时间": "2026-01-05 10:00:07",
                         "交易金额": amount, "交易余额": left, **changed})[0]


def after(left):
    return slip(A, "10.00", left, 交易时间="2026-01-06 11:00:00", 交易流水号="2026010100000000000902")


def orders(found):
    return {"as written": found, "backwards": found[::-1], "one kind after the other": found[::2] + found[1::2]}.values()


OTHER_TYPE = {"交易类型": ""}
TWO_PAYMENTS = {
    # The bank prints the closing balance of the second beside each row: 1000 - 30 - 30 - 50.
    "closing balance": ([slip(A, **OPENING), slip(left="890.00"), slip(CARDS[1], left="890.00", **OTHER_TYPE),
                         slip(A, "50.00", "890.00", 交易对手账卡号=C, 对手户名="合成丙"), after("880.00")], 5, 220),
    "closing balance, one text": ([slip(A, **OPENING), slip(left="890.00"), slip(CARDS[1], left="890.00"),
                                   slip(A, "50.00", "890.00", 交易对手账卡号=C, 对手户名="合成丙"), after("880.00")], 5, 220),
    "closing balance, one card": ([slip(A, **OPENING), slip(A, left="890.00", 摘要说明="货款一"), slip(A, left="890.00", 摘要说明="货款二"),
                                   slip(A, "50.00", "890.00", 交易对手账卡号=C, 对手户名="合成丙"), after("880.00")], 5, 220),
    "closing balance of three others": ([slip(A, **OPENING), slip(left="840.00"), slip(CARDS[1], left="840.00", **OTHER_TYPE),
                                         slip(A, "50.00", "840.00", 交易对手账卡号=C, 对手户名="合成丙"),
                                         slip(A, "50.00", "840.00", 交易对手账卡号=D, 对手户名="合成丁"), after("830.00")], 6, 270),
    # The amount came back within the second, beside an equal log number or in two halves of one amount.
    "money back, log number": ([slip(日志号="L20267731"), slip(A, "30.00", "1000.00", 收付标志="进"),
                                slip(CARDS[1], 日志号="L20267731", **OTHER_TYPE)], 3, 90),
    "money back in halves": ([slip(), slip(A, "15.00", "", 收付标志="进"), slip(A, "15.00", "", 收付标志="进"), slip(CARDS[1], **OTHER_TYPE)], 4, 90),
    "a zero balance, log number": ([slip(left="0.00", 日志号="L20267731"), slip(A, "100.00", "100.00", 收付标志="进"),
                                    slip(CARDS[1], left="0.00", 日志号="L20267731", **OTHER_TYPE)], 3, 160),
    # The bank's own number does not outweigh the balances around it.
    "closing balance, one serial number": ([slip(A, **OPENING), slip(left="940.00", 交易流水号="20260101000031"),
                                            slip(CARDS[1], left="940.00", 交易流水号="20260101000031"), after("930.00")], 4, 170),
    # The payment came back under a balance or a time the row does not write.
    "money back without its balance": ([slip(A, **OPENING), slip(A, 收付标志="进", left="", 交易时间="2026-01-05 10:00:05"), slip(),
                                        slip(CARDS[1], **OTHER_TYPE), after("960.00")], 5, 200),
    **{f"money back at {when}": ([slip(A, **OPENING), slip(), slip(A, left="1000.00", 收付标志="进", 交易时间=when),
                                  slip(CARDS[1], **OTHER_TYPE), after("960.00")], 5, 200)
       for when in ("2026-01-05", "2026-01-05 00:00:00", "2026-01-05 10:00")},
    # A movement of the opening row's own day or minute that writes no clock may stand after it.
    **{f"money in at {when}, balance {left or 'blank'}": ([slip(A, **OPENING), slip(A, left=left, 收付标志="进", 交易时间=when),
                                                          slip(), slip(CARDS[1], **OTHER_TYPE)], 4, 190)
       for when in ("2026-01-04", "2026-01-04 00:00:00", "2026-01-04 09:00") for left in ("1030.00", "")},
    "one serial number, one blank card": ([slip(A, **OPENING), slip("", left="940.00", 交易流水号="20260101000031"),
                                           slip(CARDS[1], left="940.00", 交易流水号="20260101000031"), after("930.00")], 4, 170),
    # A number under any heading beside a time that may be the day alone.
    "midnight, log number": ([slip(交易时间="2026-01-05 00:00:00", 日志号="L20267731"),
                              slip(CARDS[1], 交易时间="2026-01-05 00:00:00", 日志号="L20267731")], 2, 60),
    "the day alone, log number": ([slip(交易时间="2026-01-05", 日志号="L20267731"),
                                   slip(CARDS[1], 交易时间="2026-01-05", 日志号="L20267731", **OTHER_TYPE)], 2, 60),
    **{f"counterparty {word}": ([slip(交易对手账卡号=word, 对手户名=word), slip(CARDS[1], 交易对手账卡号=word, 对手户名=word, **OTHER_TYPE)], 2, 60)
       for word in ("-", "无", "0", "00000000", "****", "null")},
    # Nothing but a text differs, and no balance: one card.
    **{f"one card, blank balance, {name}": ([slip(A, left=""), slip(A, left="", **{name: ""})], 2, 60)
       for name in ("交易类型", "摘要说明")},
    **{f"one card, blank balance, {when}, {name}": ([slip(A, left="", 交易时间=when), slip(A, left="", 交易时间=when, **{name: ""})], 2, 60)
       for when in ("2026-01-05", "2026-01-05 00:00:00") for name in ("交易类型", "摘要说明")},
    **{f"one card, one balance, {when}": ([slip(A, 交易时间=when), slip(A, left="", 交易时间=when)], 2, 60)
       for when in ("2026-01-05", "2026-01-05 00:00:00", "2026-01-05 10:00:07")},
    "one card, one counterparty": ([slip(A, left=""), slip(A, left="", 交易对手账卡号="", 对手户名="")], 2, 60),
    "one card, blank balance, two texts": ([slip(A, left=""), slip(A, left="", 摘要说明="另一句话")], 2, 60),
}


@pytest.mark.parametrize("why", TWO_PAYMENTS)
def test_two_payments_are_counted_and_asked(client, database, make_case, why):
    found, count, total = TWO_PAYMENTS[why]
    for turn, order in enumerate(orders(found)):
        flows, booked, asked = counted(client, database, make_case, (".csv", order), name=f"SYN {turn}")
        assert (flows, booked) == (count, Decimal(total)), turn
        assert asked, turn


@pytest.mark.parametrize("unread", [
    slip(A, "30.0O", "1030.00", 收付标志="进", 交易时间="2026-01-05 09:00:00"), slip(A, left="1000.00", 收付标志=""),
    slip(A, left="1000.00", 收付标志="进", 交易时间="2026-13-05")], ids=["amount", "direction", "time"])
def test_a_row_that_could_not_be_booked_keeps_the_balance_from_proving_one_payment(client, database, make_case, unread):
    for turn, order in enumerate(orders([slip(A, **OPENING), slip(), unread, slip(CARDS[1], **OTHER_TYPE)])):
        case = make_case(f"SYN {turn}")
        bring(client, case, ".csv", carried(".csv", order))
        result, records = outcome(client, database, case)
        # In one order the balances tell the direction the row leaves blank, and it is booked.
        held = len([record for record in records if record[0] == "unresolved"])
        assert (held, result["flows"], result["total"]) in ((1, 3, Decimal(160)), (0, 4, Decimal(190))) and result["questions"], turn


UNREAD = slip(A, "3O.00", "1000.00", 收付标志="进", 交易时间="2026-01-05 09:00:00")
SERIAL = {"交易流水号": "20260101000031"}


@pytest.mark.parametrize("found,expected", [
    ([slip(A, **OPENING), slip(left="940.00", **SERIAL), UNREAD, slip("", left="940.00", **SERIAL), after("930.00")], (4, 170)),
    ([slip(A, **OPENING), slip(left="940.00", **SERIAL), UNREAD, slip(CARDS[1], left="940.00", **SERIAL), after("930.00")], (4, 170)),
    ([slip(A, **OPENING), slip(A, "5.00", "", 交易时间="2026-01-04"), slip(left="940.00", **SERIAL), slip("", left="940.00", **SERIAL)], (4, 165)),
    ([slip(A, **{**OPENING, "交易时间": "2026-01-04"}), slip(), UNREAD, slip(CARDS[1], **OTHER_TYPE)], (3, 160)),
    ([slip(A, **{**OPENING, "交易时间": "2026-01-04 00:00:00"}), slip(), UNREAD, slip(CARDS[1], **OTHER_TYPE)], (3, 160)),
    ([slip(A, **OPENING), slip(A), UNREAD, slip(A, **OTHER_TYPE)], (3, 160)),
], ids=["serial, one blank card", "serial, two cards", "serial, blank balance", "opening of a day", "opening at midnight", "one card"])
def test_what_is_not_known_between_two_rows_never_hides_a_payment(client, database, make_case, found, expected):
    for turn, order in enumerate((found, found[::-1])):
        case = make_case(f"SYN {turn}")
        bring(client, case, ".csv", carried(".csv", order))
        result, _ = outcome(client, database, case)
        assert (result["flows"], result["total"]) == (expected[0], Decimal(expected[1])) and result["questions"], turn


@pytest.mark.parametrize("when,later", [("2026-01-05", "09:00:00"), ("2026-01-05 00:00:00", "09:00:00"), ("2026-01-05 10:00", "10:00:20")])
def test_an_unread_row_later_in_a_day_or_minute_written_alone_is_seen(client, database, make_case, when, later):
    unread = {**UNREAD, "交易时间": f"2026-01-05 {later}"}
    others = [slip(A, f"{n}.00", f"{970 - n * (n + 1) // 2}.00", 交易时间=f"2026-01-1{n} 10:00:07") for n in range(1, 7)]
    found = [slip(A, **OPENING), slip(A, 交易时间=when), unread, slip(A, 交易时间=when, **OTHER_TYPE), *others]
    for turn, order in enumerate((found, found[::-1])):
        case = make_case(f"SYN {turn}")
        bring(client, case, ".csv", carried(".csv", order))
        result, _ = outcome(client, database, case)
        assert (result["flows"], result["total"]) == (9, Decimal(181)) and result["questions"], turn


@pytest.mark.parametrize("when", ["9999-12-31", "9999-12-31 00:00:00", "9999-12-31 23:59", "9999-12-31 23:59:00"])
def test_the_last_day_a_date_can_name_is_imported(client, database, make_case, when):
    found = [slip(A, **OPENING), slip(交易时间=when, **SERIAL), slip(CARDS[1], 交易时间=when, **SERIAL)]
    assert counted(client, database, make_case, (".csv", found)) == (2, Decimal(130), 0)
    flows, _, asked = counted(client, database, make_case, (".csv", [found[0], slip(交易时间=when), slip(交易时间=when, **OTHER_TYPE)]), name="SYN no number")
    assert flows == 2 or asked


def test_payments_within_seconds_of_a_whole_minute_count_once_under_two_cards(client, database, make_case):
    found = [slip(A, **OPENING), *(slip(card, left=left, 交易时间=f"2026-01-05 10:01:0{second}", **changed)
                                   for second, left in enumerate(("970.00", "940.00", "910.00")) for card, changed in zip(CARDS, ({}, OTHER_TYPE)))]
    for turn, order in enumerate((found, found[::-1])):
        assert counted(client, database, make_case, (".csv", order), name=f"SYN {turn}") == (4, Decimal(190), 0), turn


def test_a_row_that_could_not_be_booked_on_another_day_or_account_changes_nothing(client, database, make_case):
    unread = [slip(A, "3O", "990.00", 交易时间="2026-01-07 09:00:00"), slip(B, "3O", "990.00", 交易账号=B, 交易时间="2026-01-05 09:00:00")]
    case = make_case("SYN elsewhere")
    bring(client, case, ".csv", carried(".csv", [slip(A, **OPENING), slip(), *unread, slip(CARDS[1], **OTHER_TYPE)]))
    result, _ = outcome(client, database, case)
    assert (result["flows"], result["total"], result["questions"]) == (2, Decimal(130), 0)


@pytest.mark.parametrize("before,left", [
    ([], "940.00"), ([slip(A, "50.00", "890.00", 交易对手账卡号=C, 对手户名="合成丙")], "890.00"),
    ([slip(A, left="1000.00", 收付标志="进")], "970.00")], ids=["opening", "closing balance", "money back"])
def test_what_another_file_holds_of_the_second_is_never_dropped(client, database, make_case, before, left):
    """Two payments of 30. The rows that tell so are in another file, so this one proves nothing: both count, and are asked."""
    first = [slip(A, **OPENING), *before]
    second = [slip(left=left), slip(CARDS[1], left=left, **OTHER_TYPE), after(str(Decimal(left) - 10))]
    total = 170 + sum(Decimal(row["交易金额"]) for row in before)
    for turn, files in enumerate(([first + second], [first, second], [second, first])):
        flows, booked, asked = counted(client, database, make_case, *((".csv", found) for found in files), name=f"SYN {turn}")
        assert (flows, booked) == (4 + len(before), total) and asked, turn


@pytest.mark.parametrize("numbers", [("交易流水号", "20260101000031", "20260101000032"), ("日志号", "L20267731", "L20267732")], ids=["serial", "log"])
def test_a_row_without_a_number_never_joins_two_numbers(client, database, make_case, numbers):
    name, one, other = numbers
    bare, first, second = slip(), slip(CARDS[1], **{name: one}, **OTHER_TYPE), slip(CARDS[1], **{name: other}, **OTHER_TYPE)
    for turn, order in enumerate(orders([bare, first, second])):
        flows, _, asked = counted(client, database, make_case, (".csv", order), name=f"SYN {turn}")
        assert flows >= 2 and asked, turn


@pytest.mark.parametrize("second", [{}, OTHER_TYPE], ids=["card", "type"])
@pytest.mark.parametrize("one,other", [("", ""), ("20260101000031", ""), ("", "20260101000031")], ids=["neither", "first", "second"])
def test_a_running_balance_proves_one_payment_under_two_cards(client, database, make_case, one, other, second):
    """The table that could not be imported: one account, two cards, the serial number missing in one row or in both."""
    found = [slip(A, **OPENING), slip(交易流水号=one), slip(CARDS[1], 交易流水号=other, **second), after("960.00")]
    for turn, order in enumerate(orders(found)):
        assert counted(client, database, make_case, (".csv", order), name=f"SYN {turn}") == (3, Decimal(140), 0), turn


@pytest.mark.parametrize("numbered", ["交易流水号", "日志号"])
def test_a_shared_card_never_makes_two_accounts_one(client, database, make_case, numbered):
    """A payment service pays account A, which passes the money on to account E within the second. Both books write one
    card, holder, second, amount, balance, side and number, and other counterparties: every posting counts."""
    E, card = A[:-1] + "6", CARDS[0]
    first, second = [], []
    for n in range(1, 13):
        at = {"交易卡号": card, "交易时间": f"2026-01-{n:02d} 10:00:07", "收付标志": "进", "交易金额": f"{n}.00",
              "交易余额": f"{n * (n + 1) // 2}.00", "交易流水号": "", numbered: f"2026010100000000000{n:06d}"}
        first += rows(1, 1, **at, 交易对手账卡号=B, 对手户名="合成支付")
        second += rows(1, 1, **{**at, "交易账号": E}, 交易对手账卡号=A, 对手户名="合成甲")
    mixed = [row for both in zip(first, second) for row in both]
    for turn, files in enumerate(([first + second], [second + first], [mixed], [first, second], [second, first])):
        flows, total, _ = counted(client, database, make_case, *((".csv", rows_) for rows_ in files), name=f"SYN {turn}")
        assert (flows, total) == (24, Decimal(156)), turn


@pytest.mark.parametrize("numbers,count", [({}, 2), ({"日志号": "L20267731"}, 2), ({"交易流水号": "20260101000031"}, 1)], ids=["none", "log", "serial"])
def test_another_written_counterparty_is_another_payment(client, database, make_case, numbers, count):
    """One account, two cards, one balance: the counterparty each row writes tells them apart. Only a transaction number
    and a balance that are both one within one account number prove more than that (ruling of 2026-12-24)."""
    found = [slip(**numbers), slip(CARDS[1], 交易对手账卡号=C, 对手户名="合成丙", **numbers)]
    for turn, files in enumerate(([found], [found[::-1]], [found[:1], found[1:]], [found[1:], found[:1]])):
        assert counted(client, database, make_case, *((".csv", rows_) for rows_ in files), name=f"SYN {turn}")[:2] == (count, Decimal(30 * count)), turn


@pytest.mark.parametrize("cards", [1, 2])
def test_a_day_of_thousands_of_equal_amounts_stays_quick(client, database, make_case, cards):
    """Rows of the day alone whose balance never moves: comparing every pair took a minute on an idle machine. Nearly
    all the time of five times as many rows is the fixed time of an import (1.3 to 1.45 times as much); every pair compared makes
    it three times. The processor time is compared, since a busy machine takes any time."""
    def took(count):
        found = [slip((A, CARDS[1])[n % cards], 交易时间="2026-01-05", 交易对手账卡号=f"62220001{n:08d}", 对手户名=f"合成{n}") for n in range(count)]
        wall, started = time.monotonic(), time.process_time()
        assert counted(client, database, make_case, (".csv", found), name=f"SYN {count}")[:2] == (count, Decimal(30 * count))
        cpu = time.process_time() - started
        if count == 2000:
            assert time.monotonic() - wall < 45
        return cpu

    assert took(2000) < 2.5 * took(400)


def test_a_long_listing_under_two_cards_without_a_number_stays_quick(client, database, make_case):
    """Payments printed under both cards: every row was read again for each of them. Five times as many payments may
    take five times as long, not twenty-five; the processor time is compared, since a busy machine takes any time."""
    def took(count):
        paid = [dict(交易时间=f"2026-01-05 {10 + n // 3600}:{n // 60 % 60:02d}:{n % 60:02d}", left=f"{10000 - n}.00") for n in range(1, count + 1)]
        found = [slip(A, **{**OPENING, "交易余额": "10000.00"}), *(slip(card, "1.00", **one) for one in paid for card in CARDS)]
        started = time.process_time()
        assert counted(client, database, make_case, (".csv", found), name=f"SYN {count}") == (count + 1, Decimal(100 + count), 0)
        return time.process_time() - started

    assert took(1000) < 10 * took(200)