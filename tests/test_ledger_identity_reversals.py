"""Two exports of one ledger, one of which holds a payment and its 冲正 (2026-12-24).

The two rows cancel each other and no flow states them, but they stand in the book that says whether the two exports
are one ledger. All data is synthetic.
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from app import account_identity
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, _book, _busy, _read
from test_ledger_identity_readers import _totals

PARTY = "6217000000000009"


def _export(name, column, own, rows, words=(), holder="李四"):
    name, data = _book(name, column, own, rows, holder=holder)
    head, *lines = data.decode().splitlines()
    return name, "\n".join([head + ",摘要", *(f"{line},{'冲正' if row[5] in words else '转账'}" for line, row in zip(lines, rows)), ""]).encode()


def _reversed(rows, at, amount="777.00", number="SYN"):
    """``rows`` with a payment and its 冲正 after the first ``at``, and the two alone."""
    stamp, left = rows[at - 1][0], rows[at - 1][4]
    pay = (stamp + timedelta(minutes=10), PARTY, "借", Decimal(amount), left - Decimal(amount), f"{number}-PAY")
    back = (stamp + timedelta(minutes=15), PARTY, "贷", Decimal(amount), left, f"{number}-BACK")
    return [*rows[:at], pay, back, *rows[at:]], pay, back


def _later(rows, count=3):
    stamp, left = rows[-1][0], rows[-1][4]
    return [(stamp + timedelta(hours=k), COUNTERS[k], "借", Decimal(k), left - sum(range(1, k + 1)), f"SYN-M{k}") for k in range(1, count + 1)]


@pytest.mark.parametrize("card_first", [False, True])
@pytest.mark.parametrize("later", [0, 3])
def test_an_export_that_ends_at_a_payment_taken_back_is_the_same_ledger(client, make_case, later, card_first):
    cid, rows = make_case("identity reversal"), _busy()
    full, pay, _ = _reversed(rows, len(rows))
    books = [_export("acc.csv", "本方账号", ACCOUNT, [*full, *_later(full, later)], {"SYN-BACK"}),
             _export("card.csv", "本方卡号", CARD, [*rows, pay])]
    sources = [register(client, cid, book) for book in (books[::-1] if card_first else books)]
    joined, held, legs = _read(cid)
    assert joined == {CARD: ACCOUNT} and held == {} and legs == {"records": 120, "legs": 60, "held": 0}
    assert _totals(client, cid)[0]["upper"] == 60 + later
    # Without the export that holds the 冲正, the payment stands.
    withdraw(client, cid, sources[1 if card_first else 0])
    assert _read(cid)[0] == {} and _totals(client, cid)[0]["upper"] == 61


@pytest.mark.parametrize("both", [False, True])
def test_payments_taken_back_within_the_two_exports(client, make_case, both):
    cid, full, alone, words = make_case("identity reversals"), _busy(), [], set()
    for turn, at in enumerate((40, 25, 10)):
        full, _, back = _reversed(full, at, f"{700 + turn}.00", f"SYN{turn}")
        alone.append(back)
        words.add(back[5])
    register(client, cid, _export("acc.csv", "本方账号", ACCOUNT, full, words))
    register(client, cid, _export("card.csv", "本方卡号", CARD, full if both else [row for row in full if row not in alone], words))
    joined, held, _ = _read(cid)
    assert joined == {CARD: ACCOUNT} and held == {} and _totals(client, cid)[0]["upper"] == 60


@pytest.mark.parametrize("why", ["another holder", "another balance", "another book"])
def test_a_payment_taken_back_joins_no_other_ledger(client, make_case, why):
    cid, rows = make_case(f"identity reversal {why}"), _busy()
    full, pay, _ = _reversed(rows, len(rows))
    other, holder = [*rows, pay], "李四"
    if why == "another holder":
        holder = "王五"
    elif why == "another balance":
        other = [*rows, (*pay[:4], pay[4] - 1, pay[5])]
    else:
        other = [*rows, pay, *((stamp + timedelta(minutes=30), counter, side, amount, balance - 777, f"{number}X")
                               for stamp, counter, side, amount, balance, number in _later(full))]
    register(client, cid, _export("acc.csv", "本方账号", ACCOUNT, [*full, *_later(full)], {"SYN-BACK"}))
    register(client, cid, _export("card.csv", "本方卡号", CARD, other, holder=holder))
    assert _read(cid)[0] == {}


def test_one_export_read_from_two_files_states_its_reversal_once(client, make_case):
    cid, rows = make_case("identity reversal twice"), _busy()
    full, pay, _ = _reversed(rows, len(rows))
    whole = [*full, *_later(full)]
    register(client, cid, _export("acc.csv", "本方账号", ACCOUNT, whole, {"SYN-BACK"}))
    register(client, cid, _export("part.csv", "本方账号", ACCOUNT, whole[-20:], {"SYN-BACK"}))
    assert len({(own, leg) for *_, own, leg in account_identity._taken_back(cid)}) == 2 < len(account_identity._taken_back(cid))
    register(client, cid, _export("card.csv", "本方卡号", CARD, [*rows, pay]))
    assert _read(cid)[0] == {CARD: ACCOUNT} and _totals(client, cid)[0]["upper"] == 63
