"""Two numbers show two payments only where their headings call them the same: a bank's serial beside a voucher's or an order's
number says nothing (ruling of 2026-12-29). Each case is a couple of files of its own. Synthetic files only."""
from collections import Counter
from datetime import timedelta

import pytest

from app import db, same_side_pairs
from test_near_times import DAY, PEER, account, brought, payment
from test_unproved_copies import HEAD, answer, lines, questions, twin

SERIAL, VOUCHER, ORDER = "交易流水号", "凭证号", "订单号"


def paid(index, count=6, side="贷"):
    return [payment(DAY + timedelta(days=turn, hours=turn % 7, seconds=11 * turn), 700 + 13 * turn + index, 90_000 + 7 * index + 1700 * turn,
                    serial(index, turn), PEER, side) for turn in range(count)]


def serial(index, turn):
    return str(815_000_000_000_000_000 + 7_919_000_033 * (1000 * index + turn))


def other_number(index, turn):
    return str(33_000_000_000_000 + 77_003_071 * (1000 * index + turn))


def printed(own, rows, heading, balance, *more):
    """One statement under ``heading``. ``more``: further columns, ``(heading, a number per row)``."""
    head, *told = (HEAD.replace(SERIAL, heading) + lines(own, rows, balance)).split("\n")
    return "\n".join([",".join([head, *(name for name, _ in more)]),
                      *(",".join([line, *(numbers[turn] for _, numbers in more)]) for turn, line in enumerate(told))])


def told(client, case, couples):
    """``{name: (payments counted, questions)}`` of the couples ``{name: own numbers}``."""
    count = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(distinct coalesce(m.kept_id,f.id)) n from flows f
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=? group by 1""", [case])}
    asked = Counter(questions(case))
    return {name: (sum(count[own] for own in owns), sum(n for pair, n in asked.items() if set(pair) <= owns)) for name, owns in couples.items()}


# The headings of the two files, whether they name one own number, the seconds between their times, the balances; what is counted
# and asked of six payments. Without a balance, rows of two own numbers have to share the second to be asked, numbered or not.
FORMS = {(first, second, own, late, balance): expected for first, second, own, late, balance, expected in (
    (SERIAL, VOUCHER, "one", 0, "moving", (6, 0)), (SERIAL, VOUCHER, "one", 0, "none", (12, 6)),
    (SERIAL, VOUCHER, "one", 40, "moving", (12, 6)), (SERIAL, VOUCHER, "one", 40, "none", (12, 6)),
    (SERIAL, VOUCHER, "two", 0, "moving", (12, 6)), (SERIAL, VOUCHER, "two", 0, "none", (12, 6)), (SERIAL, VOUCHER, "two", 40, "moving", (12, 6)),
    (SERIAL, ORDER, "one", 0, "moving", (12, 6)), (SERIAL, ORDER, "one", 0, "none", (12, 6)),
    (SERIAL, ORDER, "one", 40, "moving", (12, 6)), (SERIAL, ORDER, "one", 40, "none", (12, 6)),
    (SERIAL, ORDER, "two", 0, "moving", (12, 6)), (SERIAL, ORDER, "two", 0, "none", (12, 6)), (SERIAL, ORDER, "two", 40, "moving", (12, 6)),
    # Two numbers of one kind are two payments; what two equal balances say against them was asked before.
    (SERIAL, SERIAL, "one", 0, "none", (12, 0)), (SERIAL, SERIAL, "one", 40, "none", (12, 0)),
    (SERIAL, SERIAL, "two", 0, "moving", (12, 0)), (SERIAL, SERIAL, "two", 0, "none", (12, 0)), (SERIAL, SERIAL, "two", 40, "moving", (12, 0)),
    (ORDER, ORDER, "one", 0, "none", (12, 0)), (ORDER, ORDER, "two", 0, "moving", (12, 0)),
    (VOUCHER, VOUCHER, "one", 40, "none", (12, 0)), (VOUCHER, VOUCHER, "two", 0, "none", (12, 0)))}


def test_numbers_of_unlike_kinds_are_no_two_payments(client, make_case):
    case, first, second, couples = make_case("kinds"), {}, {}, {}
    for index, form in enumerate(FORMS):
        one, other, own, late, balance = form
        rows, owns = paid(index), (account(index), account(index) if own == "one" else twin(index))
        again = [{**row, "at": row["at"] + timedelta(seconds=late), "number": other_number(index, turn)} for turn, row in enumerate(rows)]
        first[owns[0]], second[owns[1]], couples[form] = printed(owns[0], rows, one, balance), printed(owns[1], again, other, balance), set(owns)
    brought(client, case, first, second)
    assert told(client, case, couples) == FORMS


def test_what_else_tells_two_payments_asks_nothing(client, make_case):
    """Balances that moved twice, or two payments one file states under one kind of number. Two counterparties beside one second
    both count and are asked about: one file may have the payment company, the other the shop (091401305)."""
    case, first, second, couples = make_case("near"), {}, {}, {}
    for index, form in enumerate(("another counterparty", "other balances", "one file")):
        own, rows, balance = account(index), paid(index), "moving" if form == "other balances" else "none"
        again = [{**row, "number": other_number(index, turn)} for turn, row in enumerate(rows)]
        if form == "another counterparty":
            again = [{**row, "peer": "6000990000000000043"} for row in again]
        elif form == "other balances":
            again = [{**row, "balance": row["balance"] + 311} for row in again]
        couples[form], first[own] = {own}, printed(own, rows + again if form == "one file" else rows, SERIAL, balance)
        if form != "one file":
            second[own] = printed(own, again, VOUCHER, balance)
    brought(client, case, first, second)
    assert told(client, case, couples) == {**dict.fromkeys(couples, (12, 0)), "another counterparty": (12, 6)}


def test_a_file_with_both_kinds_is_compared_kind_by_kind(client, make_case):
    """The bank's number and a voucher's or an order's stand beside each other in the first file, one of them in the second."""
    case, first, second, couples, expected = make_case("both"), {}, {}, {}, {}
    for index, (form, heading, result) in enumerate((
            ("one serial", SERIAL, (6, 0)), ("another serial", SERIAL, (12, 0)), ("another order", ORDER, (12, 0)), ("another voucher", VOUCHER, (12, 0)),
            ("another voucher later", VOUCHER, (12, 0)), ("one voucher", VOUCHER, (12, 6)))):
        own, rows = account(index), paid(index)
        more = [(name, [str(77_000_000_000 + 7_919_003 * (100 * index + turn) + shift) for turn in range(6)]) for name, shift in ((VOUCHER, 0), (ORDER, 1))]
        again = [{**row, "at": row["at"] + timedelta(seconds=40 if form.endswith("later") else 0), "number": {
            "one serial": row["number"], "one voucher": more[0][1][turn]}.get(form, other_number(index, turn))} for turn, row in enumerate(rows)]
        first[own], second[own] = printed(own, rows, SERIAL, "none", *more), printed(own, again, heading, "none")
        couples[form], expected[form] = {own}, result
    brought(client, case, first, second)
    assert told(client, case, couples) == expected


@pytest.mark.parametrize("ours,theirs,two", [
    ({("serial", 1)}, {("serial", 2)}, True), ({("serial", 1)}, {("voucher", 2)}, False), ({("order", 1)}, {("order", 2)}, True),
    ({("serial", 1), ("voucher", 5)}, {("serial", 1), ("voucher", 6)}, False), ({("serial", 1), ("voucher", 5)}, {("serial", 2), ("voucher", 5)}, True),
    ({("serial", 1), ("voucher", 5)}, {("voucher", 6)}, True), ({("serial", 1), ("voucher", 5)}, {("voucher", 5)}, False),
    ({("核心流水号", 1)}, {("serial", 2)}, False), ({("核心流水号", 1)}, {("核心流水号", 2)}, True), (None, {("serial", 2)}, False), (None, None, False)])
def test_only_numbers_of_one_kind_differ(ours, theirs, two):
    assert same_side_pairs._two_of_a_kind(ours, theirs) == same_side_pairs._two_of_a_kind(theirs, ours) == two


def test_the_heading_says_the_kind():
    said = {name: same_side_pairs._kind_of({"column": name, "role": "trade_no"}) for name in (
        "交易流水号", "银行流水号", "流水号", "核心流水号", "凭证号", "凭证号码", "传票号", "订单号", "商户订单号", "交易单号", "")}
    assert said == {"交易流水号": "serial", "银行流水号": "serial", "流水号": "流水号", "核心流水号": "核心流水号", "凭证号": "voucher", "凭证号码": "voucher",
                    "传票号": "voucher", "订单号": "order", "商户订单号": "order", "交易单号": "交易单号", "": None}


@pytest.mark.parametrize("own", ["one", "two"])
def test_one_answer_holds_for_two_files_under_unlike_numbers(client, make_case, own):
    """The user is told how many rows the answer decides, and takes it back on any. Files that share less keep every question."""
    case, first, second, owns = make_case("answers"), {}, {}, {}
    for index, form in enumerate(("whole", "a longer book", "half")):
        one, other = account(index), account(index) if own == "one" else twin(index)
        rows = paid(index, 20)
        again = [{**row, "at": row["at"] + timedelta(seconds=40), "number": other_number(index, turn)} for turn, row in enumerate(rows)]
        if form == "a longer book":  # Rows on days the first file does not cover speak neither for nor against.
            again += [{**row, "at": row["at"] + timedelta(days=60), "number": other_number(index, 100 + turn)} for turn, row in enumerate(rows)]
        elif form == "half":
            again = [{**row, "amount": row["amount"] + (400 if turn % 2 else 0)} for turn, row in enumerate(again)]
        first[one], second[other], owns[index] = printed(one, rows, SERIAL, "moving"), printed(other, again, ORDER, "moving"), (one, other)
    brought(client, case, first, second)

    def state():
        found = Counter(questions(case))
        return client.get(f"/api/v1/cases/{case}/stats").json()["flows"], *(found[tuple(sorted(owns[index]))] for index in range(3))
    before = state()
    assert before == (140, 20, 20, 10)
    for index in (0, 1):
        rest = [0 if at == index else asked for at, asked in enumerate(before[1:])]
        assert answer(client, case, "same", *owns[index], 3) == (200, 20, None) and state() == (120, *rest)
        assert answer(client, case, "open", *owns[index], 11) == (200, 20, None) and state() == before
    assert answer(client, case, "separate", *owns[0], 5) == (200, 20, None) and state() == (140, 0, 20, 10)
    assert answer(client, case, "open", *owns[0], 0) == (200, 20, None) and state() == before
    assert answer(client, case, "same", *owns[2], 0) == (200, None, None) and state() == (139, 20, 20, 9)
