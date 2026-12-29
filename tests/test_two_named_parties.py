"""One second, one amount and one balance in two exports of one account, beside two different counterparties: an account cannot
have paid both and be left with that balance, so both count and are asked (ruling of 2026-12-29). Synthetic files only."""
from collections import Counter
from datetime import timedelta

import pytest

from app import db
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


def forms(index=0):
    """``{name: (the rows of either file, balance, payments counted, questions, rows one answer decides)}``."""
    eight, longer, batch = paid(index), [], [payment(DAY, 500 + index, 70_000 + index, "", THIRD.format(turn)) for turn in range(6)]
    longer = [*beside(eight), *({**row, "at": row["at"] + timedelta(days=60)} for row in beside(eight, 700))]
    return {
        "every row": (eight, beside(eight), "moving", 16, 8, 8),
        "a longer book": (eight, longer, "moving", 24, 8, 8),
        "one row of one": (eight[:1], beside(eight[:1]), "moving", 2, 1, None),
        "two rows of eight": (eight, [*beside(eight[:2]), *eight[2:]], "moving", 10, 2, None),
        # A masked number may be the one the other file writes whole, and may be another.
        "a masked party": (eight[:1], [{**eight[0], "peer": "6000********0999"}], "moving", 2, 1, None),
        # The bank prints the last balance of a second beside each payment of it: both files list them all.
        "a batch both list": (batch, batch[::-1], "moving", 6, 0, None),
        "a batch and one more party": (batch, [*batch, payment(DAY, 500 + index, 70_000 + index, "", PEER)], "moving", 7, 0, None),
        "another balance": (eight, [{**row, "balance": row["balance"] + 5} for row in beside(eight)], "moving", 16, 0, None),
        "another second": (eight[:1], [{**row, "at": row["at"] + timedelta(days=2)} for row in beside(eight[:1])], "moving", 2, 0, None),
        # Without a balance, or with one that never moves, nothing speaks against two payments.
        "no balance": (eight, beside(eight), "none", 16, 0, None), "a balance that stands still": (eight, beside(eight), "still", 16, 0, None),
        # A row that writes the day alone, and an amount that came back within it: the account may have paid twice.
        "a day and money back": ([{**eight[0], "at": eight[0]["at"].date()}, {**eight[0], "at": eight[0]["at"].date(), "side": "贷", "balance": eight[0]["balance"] + eight[0]["amount"]}],
                                 [{**beside(eight[:1])[0], "at": eight[0]["at"].date()}], "moving", 3, 0, None),
        "a balance of zero": (eight, beside(eight), "zero", 16, 0, None),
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
        for texts, rows in zip(files, (one, other)):
            texts[own] = HEAD + lines(own, rows, balance)
    brought(client, case, *(files[::-1] if turned else files))
    before = state(case, owns)
    assert before == {name: tuple(form[3:5]) for name, form in forms().items()}
    for name, (*_, count, asked, covered) in forms().items():
        if name not in ("every row", "a longer book", "two rows of eight"):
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
