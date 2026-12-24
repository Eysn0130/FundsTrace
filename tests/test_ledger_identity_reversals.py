"""Two exports of one ledger, one of which holds a payment and its 冲正 (2026-12-24).

The two rows cancel each other and no flow states them, but they stand in the book that says whether the two exports
are one ledger. All data is synthetic.
"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app import account_identity
from test_cross_source_support import register, withdraw
from test_ledger_identity import ACCOUNT, CARD, COUNTERS, PAYER, _book, _busy, _read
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
    register(client, cid, _export("card.csv", "本方卡号", CARD, [*rows, pay]))
    assert _read(cid)[0] == {CARD: ACCOUNT} and _totals(client, cid)[0]["upper"] == 63


def test_a_batch_taken_back_makes_no_two_payees_one(client, make_case):
    """Two people receive one batch, alike to the second and the balance. Six wrong payments taken back pay out too,
    but say nothing of the two being one."""
    cid, rows, balance, words = make_case("identity reversal batch"), [], Decimal(0), set()
    for n in range(56):
        stamp, amount = datetime(2030, 1, 2, 10, 0, 7) + timedelta(days=n), Decimal(1000 + 7 * n)
        balance += amount
        rows.append((stamp, f"62170000000001{n % 8:02d}", "贷", amount, balance, f"SYN-B-{n:03d}"))
        if n % 9 == 5:
            wrong, party = Decimal(300 + n), f"62170000000001{n % 2:02d}"
            rows += [(stamp + timedelta(hours=1), party, "贷", wrong, balance + wrong, f"SYN-W-{n:03d}"),
                     (stamp + timedelta(hours=2), party, "借", wrong, balance, f"SYN-V-{n:03d}")]
            words.add(f"SYN-V-{n:03d}")
    for name, own in (("one.csv", ACCOUNT), ("two.csv", CARD)):
        register(client, cid, _export(name, "本方账号", own, rows, words))
    joined, held, _ = _read(cid)
    assert joined == {} and set(held.values()) == {"copy_short_each_way"} and _totals(client, cid)[0]["upper"] == 112


@pytest.mark.parametrize("pair", [False, True])
def test_a_payer_that_paid_both_keeps_them_apart(client, make_case, pair):
    cid, rows, words = make_case("identity reversal payer"), _busy(), set()
    stamp, _, _, amount, _, number = rows[0]
    full = rows
    if pair:  # Of the payer's own batch number: it adds no posting to that number.
        full, _, _ = _reversed(rows, 21)
        full = [(*row[:1], PAYER, *row[2:5], number) if row[5].startswith("SYN-PAY") or row[5] == "SYN-BACK" else row for row in full]
    name, data = _export("acc.csv", "本方账号", ACCOUNT, full)
    if pair:
        lines = data.decode().splitlines()
        lines[23] = lines[23].removesuffix("转账") + "冲正"
        data = "\n".join([*lines, ""]).encode()
    register(client, cid, (name, data))
    register(client, cid, _export("card.csv", "本方卡号", CARD, rows))
    register(client, cid, _book("payer.csv", "本方账号", PAYER, [
        (stamp, ACCOUNT, "借", amount, Decimal(900), number), (stamp, CARD, "借", amount, Decimal(900) - amount, number)], holder="张三"))
    joined, held, _ = _read(cid)
    assert joined == {} and set(held.values()) == {"counter_posts_twice"}
    assert len(account_identity._taken_back(int(cid)).get(ACCOUNT, ())) == 2 * pair


def test_one_masked_writing_of_two_holders_lends_neither_its_reversal(client, make_case):
    cid, rows, masked = make_case("identity reversal masked"), _busy(), "6230****0101"
    register(client, cid, _export("full.csv", "本方账号", ACCOUNT, rows[:2]))
    register(client, cid, _export("other.csv", "本方账号", "6230999900000101",
                                  [(rows[0][0] - timedelta(days=9), PAYER, "贷", Decimal(5), Decimal(5), "SYN-O")], holder="王五"))
    register(client, cid, _export("masked.csv", "本方账号", masked, [row for at, row in enumerate(rows) if at != 30]))
    register(client, cid, _export("card.csv", "本方卡号", CARD, rows))
    before = _read(cid)[:2]
    at = rows[30][0]
    register(client, cid, _export("masked-other.csv", "本方账号", masked, [
        (at - timedelta(minutes=5), PAYER, "贷", Decimal(50), Decimal(55), "SYN-P1"), (at + timedelta(minutes=1), PAYER, "借", Decimal(20), Decimal(35), "SYN-P2"),
        (at + timedelta(minutes=2), PAYER, "贷", Decimal(20), Decimal(55), "SYN-P3")], {"SYN-P3"}, holder="王五"))
    assert _read(cid)[:2] == before and account_identity._taken_back(int(cid)) == {}


@pytest.mark.parametrize("later", [0, 3])
def test_a_table_that_writes_a_payment_plain_and_no_flag(client, make_case, later):
    """Its rows do not say which way the two moved: that they are the payment of the other export is enough."""
    cid, rows = make_case("identity reversal plus"), _busy()
    full, pay, _ = _reversed(rows, len(rows))

    def book(name, column, own, rows):
        lines = [f"{t:%Y-%m-%d %H:%M:%S},{own},李四,{party},张三,{a if side == '借' else -a},{left},{number},{'冲正' if number == 'SYN-BACK' else '转账'}"
                 for t, party, side, a, left, number in rows]
        return name, "\n".join([f"交易时间,{column},本方户名,对方账号,对方户名,交易金额,余额,交易流水号,摘要", *lines, ""]).encode()
    register(client, cid, book("acc.csv", "本方账号", ACCOUNT, [*full, *_later(full, later)]))
    register(client, cid, book("card.csv", "本方卡号", CARD, [*rows, pay]))
    [(member, ledger)] = _read(cid)[0].items()
    assert {member, ledger} == {CARD, ACCOUNT} and _totals(client, cid)[0]["upper"] == 61 + later


@pytest.mark.parametrize("why", ["each leaves out the other's", "the balance stands still"])
def test_pairs_one_export_leaves_out_part_nothing(client, make_case, why):
    cid, rows = make_case("identity reversal left out"), _busy(120)
    full, pay, back = _reversed(rows, 60)
    card, words = rows, {"SYN-BACK"}
    if why.startswith("each"):
        card, _, _ = _reversed(rows, 30, "555.00", "SYN2")
        words.add("SYN2-BACK")
    else:  # And the export misses another row.
        full = [(*row[:4], back[4], row[5]) if row is pay else row for at, row in enumerate(full) if at != 40]
    register(client, cid, _export("acc.csv", "本方账号", ACCOUNT, full, words))
    register(client, cid, _export("card.csv", "本方卡号", CARD, card, words))
    assert _read(cid)[0] == {CARD: ACCOUNT} and _totals(client, cid)[0]["upper"] == 120
