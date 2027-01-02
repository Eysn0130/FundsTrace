"""One account in two exports that agree in second, amount and side and differ in the counterparty alone: one may name the payment
company and the other the shop, so both count and are asked, one question for the two files (rulings of 2026-12-29). Synthetic files only."""
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from itertools import product

import pytest

from app import account_identity, db
from test_mirror_pending_groups import export_import
from test_near_times import DAY, PEER, account, brought, payment
from test_unproved_copies import HEAD, answer, lines, questions

THIRD = "6000990000000000{:03}"


def paid(index, count=8):
    """Payments and receipts one after another, each beside a counterparty of its own."""
    rows, held = [], 90_000 + 700 * index
    for turn in range(count):
        amount = 700 + 13 * turn + 200 * index
        held += amount if turn % 3 == 2 else -amount
        rows.append(payment(DAY + timedelta(days=turn, hours=turn % 7, seconds=11 * turn), amount, held, "", THIRD.format(turn + 100), "贷" if turn % 3 == 2 else "借"))
    return rows


def beside(rows, first=500):
    return [{**row, "peer": THIRD.format(first + turn)} for turn, row in enumerate(rows)]


def dated(rows):
    return [{**row, "at": row["at"].date()} for row in rows]


def back(row):
    return {**row, "side": "贷", "balance": row["balance"] + row["amount"]}


def forms(index=0):
    """``{name: (the rows of either file, the balance of either, payments counted, questions, rows one answer decides)}``."""
    eight, batch = paid(index), [payment(DAY, 500 + index, 70_000 + index, "", THIRD.format(turn)) for turn in range(6)]
    longer = [*beside(eight), *({**row, "at": row["at"] + timedelta(days=60)} for row in beside(eight, 700))]
    last = payment(DAY + timedelta(days=20), 900 + index, 60_000 + index, "", PEER)
    days, other = dated(eight), [{**row, "amount": row["amount"] + 5} for row in dated(eight[3:])]
    return {
        "every row": (eight, beside(eight), "moving", 16, 8, 8),
        "a longer book": (eight, longer, "moving", 24, 8, 8),
        "one row of one": (eight[:1], beside(eight[:1]), "moving", 2, 1, None),
        "two rows of eight": (eight, [*beside(eight[:2]), *eight[2:]], "moving", 10, 2, 2),
        # Files that agree in fewer rows are asked row by row.
        "two rows of files that differ": (eight, [*beside(eight[:2]), *({**row, "amount": row["amount"] + 5, "balance": row["balance"] + 5} for row in eight[2:])], "moving", 16, 2, None),
        # A masked number may be the one the other file writes whole, and may be another.
        "a masked party": (eight[:1], [{**eight[0], "peer": "6000********0999"}], "moving", 2, 1, None),
        # The bank prints the last balance of a second beside each payment of it: both files list them all.
        "a batch both list": (batch, batch[::-1], "moving", 6, 0, None),
        "a batch and one more party": (batch, [*batch, payment(DAY, 500 + index, 70_000 + index, "", PEER)], "moving", 7, 0, None),
        "another balance": (eight, [{**row, "balance": row["balance"] + 5} for row in beside(eight)], "moving", 16, 0, None),
        "another second": (eight[:1], [{**row, "at": row["at"] + timedelta(days=2)} for row in beside(eight[:1])], "moving", 2, 0, None),
        # A balance that is missing, zero or never moves says nothing, neither for nor against: the second is asked.
        "no balance": (eight, beside(eight), "none", 16, 8, 8), "a balance that stands still": (eight, beside(eight), "still", 16, 8, 8),
        "a balance of zero": (eight, beside(eight), "zero", 16, 8, 8), "a balance in one file": (eight, beside(eight), ("moving", "none"), 16, 8, 8),
        "a crowd without a balance": ([payment(DAY, 500 + index, 0, "", THIRD.format(turn)) for turn in range(80)],
                                      [payment(DAY, 500 + index, 0, "", THIRD.format(turn)) for turn in range(1, 81)], "none", 81, 1, None),
        # Days alone: the balance tells, or else the two files as a whole.
        "a day": (days[:1], dated(beside(eight[:1])), "moving", 2, 1, None),
        "days without a balance": (days, dated(beside(eight)), "none", 16, 8, 8),
        "days, two rows of eight": (days, [*dated(beside(eight[:2])), *days[2:]], "none", 10, 2, 2),
        "days of files that differ": (days, [*dated(beside(eight[:3])), *other], "none", 16, 0, None),
        # The amount came back: between the two only where both files list it, after the one and before the other.
        "a day and money back": (dated([eight[0], back(eight[0])]), dated(beside(eight[:1])), "moving", 3, 1, None),
        "money back after both": ([*eight, last, back(last)], [*eight, *beside([last]), back(last)], "moving", 11, 1, None),
        "money back between": ([*eight, last, back(last)], [*eight, back(last), *beside([last])], "moving", 11, 0, None),
        "money back between, newest first": ([*eight, last, back(last)][::-1], [*eight, back(last), *beside([last])], "moving", 11, 0, None),
    }


def state(case, owns):
    count = {row["own"]: row["n"] for row in db.q_raw("""select f.self_account own,count(distinct coalesce(m.kept_id,f.id)) n from flows f
        left join fact_fold_members m on m.case_id=f.case_id and m.flow_id=f.id where f.case_id=? group by 1""", [case])}
    asked = Counter(questions(case))
    return {name: (count[own], asked[own, own]) for name, own in owns.items()}


@pytest.mark.parametrize("turned", [False, True], ids=["one file first", "the other first"])
def test_one_balance_beside_two_counterparties_is_asked(client, make_case, turned):
    case, files, owns = make_case("two parties"), ({}, {}), {}
    for index, name in enumerate(forms()):  # Amounts of its own for each account: only the two files of one are compared.
        one, other, balance, *_ = forms(index)[name]
        owns[name] = own = account(index)
        for texts, rows, says in zip(files, (one, other), (balance, balance) if isinstance(balance, str) else balance):
            texts[own] = HEAD + lines(own, rows, says)
    brought(client, case, *(files[::-1] if turned else files))
    before = state(case, owns)
    assert before == {name: tuple(form[3:5]) for name, form in forms().items()}
    for name, (*_, count, asked, covered) in forms().items():
        if name not in ("every row", "two rows of eight", "a balance in one file", "days, two rows of eight"):
            continue
        own, decided = owns[name], covered or 1
        assert answer(client, case, "same", own, own) == (200, covered, None), name
        assert state(case, owns) == {**before, name: (count - decided, asked - decided)}, name
        assert answer(client, case, "open", own, own) == (200, covered, None) and state(case, owns) == before, name
    own = owns["every row"]
    assert answer(client, case, "separate", own, own, 3) == (200, 8, None) and state(case, owns) == {**before, "every row": (16, 0)}


def test_one_file_that_lists_both_is_not_asked(client, make_case):
    """What one file lists beside one second and balance are payments of a batch."""
    case, own, rows = make_case("one file"), account(1), paid(1)
    brought(client, case, {own: HEAD + lines(own, sorted([*rows, *beside(rows)], key=lambda row: row["at"]))})
    assert state(case, {"both": own}) == {"both": (16, 0)}


COMPANY = ("虚构支付网络", "8800990000000012")
SHOPS = [(f"虚构{name}有限公司", f"89009900000000{turn:02}") for turn, name in enumerate(("文化", "物流", "食品", "纺织"))]


def exports(balance=True, numbers=None):
    """Two exports of fifteen payments, four of them purchases: the one names the company, the other the shop (the shape of the
    examiner's cases S990 to S993). ``numbers``: the transaction numbers of either file."""
    files, held = ([], []), Decimal(90_000)
    for turn in range(15):
        receipt, purchase = turn % 3 == 2, turn in (4, 6, 9, 12)
        amount = Decimal("290.13") + 71 * turn
        held += amount if receipt else -amount
        for at, rows in enumerate(files):
            name, number = (COMPANY, SHOPS[(4, 6, 9, 12).index(turn)])[at] if purchase else (f"虚构往来{turn}", f"60009900000000{turn:05}")
            rows.append([OWN, "虚构甲", str(DAY + timedelta(days=turn, hours=turn % 5, seconds=7 * turn)), "" if receipt else str(amount), str(amount) if receipt else "",
                         *([str(held)] if balance else []), name, number, "消费" if purchase else "货款", *([str(numbers[at] + turn)] if numbers else [])])
    head = ["本方账号", "本方户名", "交易时间", "支出金额", "收入金额", *(["账户余额"] if balance else []), "对方户名", "对方账号", "摘要", *(["交易流水号"] if numbers else [])]
    return [{OWN: "\n".join(map(",".join, [head, *rows])) + "\n"} for rows in files]


OWN = account(1)


@pytest.mark.parametrize("form, count, asked", [({}, 19, 4), ({"balance": False}, 19, 4), ({"numbers": (815_000_000_000_000_017,) * 2}, 15, 0)],
                         ids=["a balance", "neither number nor balance", "one number"])
def test_the_company_in_one_export_and_the_shop_in_the_other_is_one_question(client, make_case, form, count, asked):
    case = make_case("two exports")
    brought(client, case, *exports(**form))
    assert state(case, {"own": OWN})["own"] == (count, asked)
    if not asked:
        return
    [shown] = {(item["covers_rows"], item["covers_accounts"], tuple(item["covers_amounts"].items())) for key in {row["group_key"] for row in db.q_raw(
        "select group_key from same_side_group_pairs where case_id=?", [case])} for item in client.get(f"/api/v1/cases/{case}/same-side-groups/{key}/pairs").json()["items"]}
    assert shown == (4, None, (("CNY", f"{sum(290 + 71 * turn for turn in (4, 6, 9, 12))}.52"),))
    assert answer(client, case, "same", OWN, OWN) == (200, 4, None) and state(case, {"own": OWN})["own"] == (15, 0)
    # The answer goes with an exported case, and is taken back there as a whole.
    _, restored = export_import(client, case)
    account_identity.ensure_all()
    assert account_identity.wait_idle(120) and state(restored, {"own": OWN})["own"] == (15, 0)
    assert answer(client, restored, "open", OWN, OWN) == (200, 4, None) and state(restored, {"own": OWN})["own"] == (19, 4)


def test_an_answer_decides_the_pairs_it_was_shown_with_and_a_file_that_names_nobody_changes_nothing(client, make_case):
    """Rulings of 2026-12-30: a print without a counterparty speaks neither for nor against, whether it comes before the answer or
    after; a payment that a later file adds is asked, and taking the answer back leaves that question alone."""
    case, (company, shop) = make_case("three exports"), exports(balance=False)
    rows = [line.split(",") for line in company[OWN].splitlines()]
    nobody = {OWN: "\n".join(",".join([*row[:5], "", "", *row[7:]] if turn else row) for turn, row in enumerate(rows)) + "\n"}
    later = [{OWN: text[OWN] + ",".join([OWN, "虚构甲", str(DAY + timedelta(days=30, hours=3, seconds=5)), "87.65", "", *party, "消费"]) + "\n"}
             for text, party in ((company, COMPANY), (shop, SHOPS[0]))]

    def now():
        return state(case, {"own": OWN})["own"]
    brought(client, case, company, shop)
    assert now() == (19, 4)
    brought(client, case, nobody)
    assert now() == (19, 4)
    assert answer(client, case, "same", OWN, OWN, 2) == (200, 4, None) and now() == (15, 0)
    brought(client, case, {OWN: nobody[OWN].replace("虚构甲", "虚构甲 ")}, *later)
    assert now() == (17, 1)
    assert answer(client, case, "open", OWN, OWN, 1) == (200, 4, None) and now() == (21, 5)
    assert answer(client, case, "separate", OWN, OWN, 4) == (200, 5, None) and now() == (21, 0)


@pytest.mark.parametrize("mark", ["\\N", "NULL", "-", "无"])
def test_a_cell_that_stands_for_no_party_meets_the_named_one_as_a_blank(client, make_case, mark):
    """Two exports, one of which writes a mark where nobody is named: one payment each, whichever of them prints a balance."""
    case, files, owns = make_case("marks"), ({}, {}), []
    for index, (balance, cells) in enumerate(product(((True, True), (True, False), (False, True), (False, False)), ("both", "name", "account"))):
        own = account(index)
        owns.append(own)
        for turn, texts in enumerate(files):
            held, written = Decimal(90000 + 500 * index), ["本方账号,本方户名,交易时间,支出金额,收入金额,账户余额,对方户名,对方账号,摘要"]
            for at in range(6):
                held -= (amount := Decimal(100 + 7 * at + 100 * index) + Decimal("0.13"))
                name, number = f"虚构乙{at}", f"60009900000000{at:05}"
                if turn and at in (1, 4):
                    name, number = mark if cells != "account" else name, mark if cells != "name" else number
                written.append(",".join([own, "虚构甲", f"{DAY + timedelta(days=at, seconds=7 * at)}", f"{amount}", "", str(held) if balance[turn] else "", name, number, "x"]))
            texts[own] = "\n".join(written) + "\n"
    brought(client, case, *files)
    assert state(case, {own: own for own in owns}) == {own: (6, 0) for own in owns}
