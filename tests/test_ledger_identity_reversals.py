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
    """Its rows do not say which way the two moved: that they are the payment of the other export is enough. The
    payment was taken back and should not count: 60 is right, and one too many is counted, as before (the pairing
    across files reads the kept rows of such a table the wrong way round)."""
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


@pytest.mark.parametrize("taken_back", [False, True])
def test_money_that_stayed_in_one_book_keeps_the_two_apart(client, make_case, taken_back):
    """One took its 777 back; the other passed it on to somebody else, from the balance it left."""
    cid, rows = make_case("identity reversal stayed"), _busy(120)
    stamp, left, early, base = rows[59][0], rows[59][4], rows[29][0], rows[29][4]
    got = (stamp + timedelta(minutes=10), COUNTERS[1], "贷", Decimal(777), left + 777, "SYN-W1")
    pair = [got, (stamp + timedelta(minutes=30), COUNTERS[1], "借", Decimal(777), left, "SYN-BACK")] if taken_back else []
    guest = [(early + timedelta(minutes=5), COUNTERS[2], "贷", Decimal(333), base + 333, "SYN-G1"),
             (early + timedelta(minutes=9), COUNTERS[3], "借", Decimal(333), base, "SYN-G2")]
    register(client, cid, _export("acc.csv", "本方账号", ACCOUNT, [*rows[:30], *guest, *rows[30:60], *pair, *rows[60:]], {"SYN-BACK"}), 120)
    register(client, cid, _export("card.csv", "本方卡号", CARD, [
        *rows[:60], got, (stamp + timedelta(minutes=50), COUNTERS[4], "借", Decimal(777), left, "SYN-X9"), *rows[60:]]), 120)
    assert _read(cid)[0] == {} and _totals(client, cid)[0]["upper"] == 244


def _written(name, column, own, rows, backwards=False):
    """An export with its currency column; ``rows`` end with their currency where it is not CNY."""
    lines = [f"{row[0]:%Y-%m-%d %H:%M:%S},{own},李四,{row[1]},张三,{row[2]},{row[3]:.2f},{row[6] if len(row) > 6 else 'CNY'},"
             f"{'' if row[4] is None else format(row[4], '.2f')},{row[5]},"
             f"{'冲正' if row[5] == 'SYN-BACK' else '转账'}" for row in rows]
    head = f"交易时间,{column},本方户名,对方账号,对方户名,借贷标志,交易金额,币种,余额,交易流水号,摘要"
    return name, "\n".join([head, *(lines[::-1] if backwards else lines), ""]).encode()


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize("why", ["passed on in the moment of the next row", "received and passed on in one moment", "both, at the end",
                                 "received again at the end"])
def test_money_that_stayed_keeps_the_two_apart_in_whatever_order_a_moment_is_printed(client, make_case, why, backwards):
    """The balance says that a row of this export alone went on from the money, though a common row stands in its moment."""
    cid, rows, much = make_case("identity reversal moments"), _busy(120), Decimal(777)
    cut = 120 if "end" in why else 60
    stamp, left, early, base = rows[cut - 1][0], rows[cut - 1][4], rows[29][0], rows[29][4]
    guest = [(early + timedelta(minutes=5), COUNTERS[2], "贷", Decimal(333), base + 333, "SYN-G1"),
             (early + timedelta(minutes=9), COUNTERS[3], "借", Decimal(333), base, "SYN-G2")]
    first, last, held = ("借", "贷", left - much) if "again" in why else ("贷", "借", left + much)
    got = (stamp + timedelta(minutes=10), COUNTERS[1], first, much, held, "SYN-W1")
    back = (stamp + timedelta(minutes=30), COUNTERS[1], last, much, left, "SYN-BACK")
    if "again" in why:
        other = [(stamp + timedelta(minutes=20), COUNTERS[4], "借", much, held, "SYN-X9"), back]
    else:
        other = [got, (rows[60][0] if "next" in why else got[0], COUNTERS[4], "借", much, left, "SYN-X9")]
    register(client, cid, _written("acc.csv", "本方账号", ACCOUNT, [*rows[:30], *guest, *rows[30:cut], got, back, *rows[cut:]], backwards), 120)
    register(client, cid, _written("card.csv", "本方卡号", CARD, [*rows[:cut], *other, *rows[cut:]], backwards), 120)
    # The card's 冲正 returns its balance exactly past SYN-X9, whatever party it names (ruling of 2026-12-27): those two leave.
    assert _read(cid)[0] == {} and _totals(client, cid)[0]["upper"] == (242 if "again" in why else 244)


@pytest.mark.parametrize("taken_back", [False, True])
@pytest.mark.parametrize("why", ["passed on", "passed on in the moment of the next row", "paid, and received again at the end"])
def test_money_passed_on_in_a_row_without_a_balance_keeps_the_two_apart(client, make_case, why, taken_back):
    """Each states money alone that came and went: what one took back is not left out to hide it."""
    cid, rows, much = make_case("identity reversal blank"), _busy(120), Decimal(777)
    end = "end" in why
    cut = 120 if end else 60
    stamp, left, early, base = rows[cut - 1][0], rows[cut - 1][4], rows[29][0], rows[29][4]
    guest = [(early + timedelta(minutes=5), COUNTERS[2], "贷", Decimal(333), base + 333, "SYN-G1"),
             (early + timedelta(minutes=9), COUNTERS[3], "借", Decimal(333), base, "SYN-G2")]
    first, last, held = ("借", "贷", left - much) if end else ("贷", "借", left + much)
    got = (stamp + timedelta(minutes=10), COUNTERS[1], first, much, held, "SYN-W1")
    back = (stamp + timedelta(minutes=30), COUNTERS[1], last, much, left, "SYN-BACK")
    at = rows[60][0] if "moment" in why else stamp + timedelta(minutes=20 if end else 50)
    on = (at, COUNTERS[4], "借", much, None, "SYN-X9")
    register(client, cid, _written("acc.csv", "本方账号", ACCOUNT, [
        *rows[:30], *guest, *rows[30:cut], *([got, back] if taken_back else []), *rows[cut:]]), 120)
    # The receipt at the end is an ordinary one there.
    name, data = _written("card.csv", "本方卡号", CARD, [*rows[:cut], *([on, back] if end else [got, on]), *rows[cut:]])
    register(client, cid, (name, data.replace("冲正".encode(), "转账".encode())), 120)
    assert _read(cid)[0] == {} and _totals(client, cid)[0]["upper"] == 244


@pytest.mark.parametrize("dollars", [0, 1])
def test_a_row_of_another_currency_says_nothing_of_where_the_money_went(client, make_case, dollars):
    cid, rows = make_case("identity reversal currencies"), _busy()
    stamp, left, much = rows[-1][0], rows[-1][4], Decimal(777)
    pay = (stamp + timedelta(minutes=10), COUNTERS[0], "借", much, left - much, "SYN-W1")
    back = (stamp + timedelta(minutes=30), COUNTERS[0], "贷", much, left, "SYN-BACK")
    usd = [(stamp + timedelta(minutes=12), COUNTERS[1], "贷", Decimal(9), Decimal(109), "SYN-U1", "USD")][:dollars]
    later = [(stamp + timedelta(hours=k), COUNTERS[k], "借", Decimal(k), left - sum(range(1, k + 1)), f"SYN-M{k}") for k in (1, 2, 3)]
    register(client, cid, _written("acc.csv", "本方账号", ACCOUNT, [*rows, pay, *usd, back, *later]), 120)
    register(client, cid, _written("card.csv", "本方卡号", CARD, [*rows, pay, *usd]), 120)
    assert len(_read(cid)[0]) == 1 and _totals(client, cid)[0]["upper"] == 63 + dollars


@pytest.mark.parametrize("why", ["kept by one", "a placeholder number", "two receipts and no flag"])
def test_without_a_balance_a_number_does_not_say_it_was_taken_back(client, make_case, why):
    cid, start = make_case("identity reversal no balance"), datetime(2030, 1, 2, 10, 0, 7)
    same = [(start + timedelta(hours=7 * n), f"62170000000002{n % 12:02d}", 1 if n % 2 else -1, 100 + 3 * (n % 97), f"SYNB{n:08d}") for n in range(220)]
    at, number, flagless = same[100][0], "0" if "placeholder" in why else "SYNW00000001", "no flag" in why
    way = -1 if flagless else 1
    pair = [(at + timedelta(minutes=10), PARTY, way, 777, number), (at + timedelta(minutes=40), PARTY, -way, 777, number)]
    other = [(row[0], row[1], 1, *row[3:]) for row in pair] if flagless else pair[:1]
    own = [(at + timedelta(minutes=20 + k), "6217000000000203", 1, 911 + k, f"SYNO{k:08d}") for k in range(6)]

    def book(name, column, own, rows, back=None, flagless=False):
        lines = [f"{row[0]:%Y-%m-%d %H:%M:%S},{own},李四,{row[1]},张三,"
                 + (f"{row[2] * row[3]}" if flagless else f"{'贷' if row[2] > 0 else '借'},{row[3]}") + f",{row[4]},{'冲正' if row is back else '转账'}"
                 for row in sorted(rows, key=lambda row: row[0])]
        return name, "\n".join([f"交易时间,{column},本方户名,对方账号,对方户名,{'' if flagless else '借贷标志,'}交易金额,交易流水号,摘要", *lines, ""]).encode()
    register(client, cid, book("acc.csv", "本方账号", ACCOUNT, [*same, *pair, *own], pair[1], flagless), 120)
    register(client, cid, book("card.csv", "本方卡号", CARD, [*same, *other]), 120)
    joined, held, _ = _read(cid)
    assert joined == {} and [{*pair} for pair in held] == [{ACCOUNT, CARD}]
    assert account_identity._taken_back(int(cid)).get(ACCOUNT)


@pytest.mark.parametrize("why", ["used in one second by a common row", "used after rows of the moment it came", "beyond the days of both",
                                 "one export writes no number", "one number on two postings", "the only dollars of one"])
def test_what_the_rows_as_stated_hold_against_two_ledgers_stands(client, make_case, why):
    """Leaving out the payment that one export pairs off with its 冲正 hides nothing the two say against being one."""
    cid, rows, much = make_case("identity reversal stated"), _busy(120), Decimal(777)
    cut = 60 if why.startswith("used") else 120
    stamp, left, early, base = rows[cut - 1][0], rows[cut - 1][4], rows[29][0], rows[29][4]
    guest = [(early + timedelta(minutes=5), COUNTERS[2], "贷", Decimal(333), base + 333, "SYN-G1"),
             (early + timedelta(minutes=9), COUNTERS[3], "借", Decimal(333), base, "SYN-G2")]

    def at(minutes, side, amount, balance, number, counter=1, *unit):
        return (stamp + timedelta(minutes=minutes), COUNTERS[counter], side, Decimal(amount), balance, number, *unit)
    got, back = at(10, "贷", much, left + much, "SYN-W1"), at(15, "借", much, left, "SYN-BACK")
    acc, card = [*rows], [*rows]
    if why.startswith("used in"):
        shared = [at(40, "借", much, left, "SYN-X"), at(40, "借", 5, left - 5, "SYN-Y", 3), at(41, "贷", 5, left, "SYN-Z", 3)]
        acc[cut:cut] = [got, back, at(20, "贷", much, left + much, "SYN-W2", 2), *shared]
        card[cut:cut] = [got, *shared]
    elif why.startswith("used after"):
        shared, spent = [at(10, "贷", 3, left + 3, "SYN-Y", 3), at(10, "借", 3, left, "SYN-Z", 3)], at(40, "借", much, left, "SYN-X")
        acc[cut:cut] = [*shared, got, back, at(20, "贷", much, left + much, "SYN-W2", 2), spent]
        card[cut:cut] = [*shared, got, spent]
    elif why.startswith("beyond"):
        acc = [*rows[:30], *guest, *rows[30:], got, at(30, *back[2:])]
        card += [got, at(50, "借", much, None, "SYN-X"), *(at(1440 * day, "借", day - 1, left - day * (day - 1) // 2, f"SYN-M{day}") for day in (2, 3, 4))]
    elif why.startswith("one export"):
        stamp, left = rows[0][0] - timedelta(minutes=60), Decimal(20000)
        got = at(10, "贷", much, left + much, "SYN-W1")
        acc = [got, at(30, "借", much, left, "SYN-BACK"), *rows[:30], *guest, *rows[30:]]
        card = [(*row[:5], "") for row in (got, at(40, "借", much, None, ""), *rows)]
    elif why.startswith("one number"):
        paid = at(10, "借", much, left - much, "")
        acc = [*rows[:30], (*guest[0][:2], "借", Decimal(50), base - 50, "SYN-P9"), (*guest[1][:2], "贷", Decimal(50), base, "SYN-P8"),
               *rows[30:], paid, at(15, "贷", much, left, "SYN-BACK")]
        card += [(*paid[:5], "SYN-P9")]
    else:
        dollars = at(10, "贷", much, Decimal(1777), "SYN-W1", 1, "USD")
        acc += [at(5, "贷", 1000, Decimal(1000), "SYN-U1", 2, "USD"), dollars, at(15, "借", much, Decimal(1000), "SYN-BACK", 1, "USD"),
                at(20, "借", 400, Decimal(600), "SYN-U2", 3, "USD")]
        card += [dollars]
    register(client, cid, _written("acc.csv", "本方账号", ACCOUNT, acc), 120)
    register(client, cid, _written("card.csv", "本方卡号", CARD, card), 120)
    joined, held, _ = _read(cid)
    reason = "copy_serial_differs" if why.startswith("one number") else "copy_currency_unproved" if "dollars" in why else "copy_union_open"
    assert account_identity._taken_back(int(cid)).get(ACCOUNT) and joined == {}
    assert [({*pair}, found) for pair, found in held.items()] == [({ACCOUNT, CARD}, reason)]
    assert _totals(client, cid)[0]["upper"] == len(acc) - 2 + len(card)


def test_a_cancelled_pair_keeps_its_zoned_clock_for_the_ledger_comparison(client, make_case):
    cid, entries = make_case(), _busy(4)
    full, paid, back = _reversed(entries, len(entries))
    name, content = _export("zone.csv", "本方账号", ACCOUNT, full, {"SYN-BACK"})
    for stamp, *_ in full:
        text = stamp.strftime("%Y-%m-%d %H:%M:%S").encode()
        content = content.replace(text, text + b"+08:00")
    register(client, cid, (name, content))
    _read(cid)
    legs = account_identity._taken_back(cid)[ACCOUNT]
    assert {leg.clock for leg in legs} == {("utc", row[0] - timedelta(hours=8), False) for row in (paid, back)}
