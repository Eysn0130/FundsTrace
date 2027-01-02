"""Many rows of one flag whose own two balances stand their amount apart the other way (2026-12-26): a book that prints
fee refunds as 出 while its balance rises. The balances alone turn them; no word of the rows is asked."""

from collections import Counter
from datetime import datetime, timedelta
import random

import pytest

from app import table_import, table_restorations
from test_table_restorations import A, B, C, HEADERS, _csv, _parse, _row

LEAST = table_restorations.SEVERAL_AMOUNTS


class Book:
    """Postings one after another; ``put`` writes the flag as the money moved, or the other one (``wrong``)."""

    def __init__(self, seed=1, level=50000, start=datetime(2030, 1, 1, 8)):
        self.random, self.level, self.time, self.rows, self.wrong = random.Random(seed), level, start, [], []
        self.amounts = set()

    def amount(self):
        while (amount := self.random.randint(1000, 900000)) in self.amounts:
            pass
        self.amounts.add(amount)
        return amount / 100

    def put(self, way, amount=None, wrong=False, later=None, printed=True, text="转账", balance=None, sign="", debt=False):
        amount = self.amount() if amount is None else amount
        self.time += timedelta(minutes=self.random.randint(70, 400)) if later is None else later
        self.level = round(self.level + (amount if (way == "in") != debt else -amount), 2)
        flag = "进" if (way == "in") != wrong else "出"
        if printed:
            self.rows.append(_row(str(self.time), self.random.choice((B, C)), f"{sign}{amount:.2f}", flag,
                                  f"{self.level:.2f}" if balance is None else balance, f"SYN-{len(self.rows)}", text))
            self.wrong.append(wrong)
        return amount

    def plain(self, count=8):
        for _ in range(count):
            self.put("in" if self.random.random() < .5 or self.level < 20000 else "out")

    def read(self, order=None, rows=None):
        """[(whether money came in, whether it asks, details)] per row, None where it does not count."""
        rows = self.rows if rows is None else rows
        order = list(range(len(rows))) if order is None else order
        read, result = _parse([rows[at] for at in order]), [None] * len(rows)
        for line, at in enumerate(order, 2):
            _, flow, details = read[line]
            result[at] = flow and (flow[1] == A, bool(details.get("amount_sign_question")), details)
        return result

    def outcome(self, **options):
        """Counter of (turned, asks) of the wrong rows, after a check that every other row stands as it moved."""
        read, found = self.read(**options), Counter()
        for row, wrong, seen in zip(self.rows, self.wrong, read):
            if wrong:
                found[(seen[0] != (row[4] == "进")), seen[1]] += 1
            else:
                assert seen[0] == (row[4] == "进"), row
        return dict(found)


TURNED, AS_WRITTEN, ASKED = (True, False), (False, True), (True, True)    # ASKED: as the balances say, with a question


def _refunds(count=LEAST, way="in", seed=1, **options):
    book = Book(seed)
    book.plain(20)
    for n in range(count):
        book.put(way, wrong=True, **options)
        book.plain(5 if n % 3 else 0)    # every third one stands next to another
    book.plain(20)
    return book


@pytest.mark.parametrize("way", ["in", "out"])
@pytest.mark.parametrize("text", ["退费", "转账", "消费支出"])
def test_many_rows_against_their_flag_move_as_the_balances_say(way, text):
    book = _refunds(way=way, text=text)
    assert book.outcome() == {TURNED: LEAST}
    assert {seen[2]["direction_basis"] for seen, wrong in zip(book.read(), book.wrong) if wrong} == {"source_running_balance"}


@pytest.mark.parametrize("order", ["newest first", "shuffled"])
def test_the_clock_and_not_the_printed_order_is_followed(order):
    book = _refunds()
    places = list(range(len(book.rows)))[::-1]
    if order == "shuffled":
        random.Random(3).shuffle(places)
    assert book.outcome(order=places) == {TURNED: LEAST}


def test_one_amount_too_few_asks_about_each():
    assert _refunds(LEAST - 1).outcome() == {ASKED: LEAST - 1}


def test_more_than_ten_of_few_amounts_stay_as_written():
    book = Book()
    book.plain(20)
    for n in range(12):
        book.put("in", 10 + n % 4, wrong=True)
        book.plain(6)
    assert book.outcome() == {AS_WRITTEN: 12}


def test_equal_amounts_are_no_further_proof():
    book = Book()
    book.plain(20)
    for _ in range(3 * LEAST):
        book.put("in", 88.5, wrong=True)
        book.plain(6)
    found = book.outcome()
    assert TURNED not in found


def test_each_flag_needs_its_own_proof():
    book = Book()
    book.plain(20)
    for n in range(LEAST):
        book.put("in", wrong=True)
        book.plain(5)
        if n < 3:
            book.put("out", wrong=True)
            book.plain(5)
    book.plain(20)
    # Three gaps are left where the others stand as written: too torn for eight amounts.
    assert book.outcome() == {AS_WRITTEN: LEAST + 3}


def test_rows_left_out_at_random():
    """A gap for every five amounts at most: the same rows in a torn ledger ask."""
    for lost, expected in ((1, TURNED), (4, ASKED)):
        book = Book()
        book.plain(20)
        for n in range(LEAST):
            book.put("in", wrong=True)
            book.plain(4)
            if n < lost:
                book.put("in", printed=False)
            book.plain(4)
        assert book.outcome().get(expected) == LEAST, lost


@pytest.mark.parametrize("shown", [0, 3])
def test_receipts_left_out_and_passed_on_in_halves(shown):
    """Each receipt is paid on in two equal halves and the export leaves it out: the first half seems to come in."""
    book = Book()
    book.plain(20)
    for n in range(2 * LEAST):
        half = book.amount()
        book.put("in", 2 * half, printed=n < shown)
        for _ in range(2):
            book.put("out", half, later=timedelta(minutes=9))
        book.plain(5)
    book.outcome()    # nothing turned


def test_a_ledger_that_passes_half_of_its_receipts_on():
    """The half is paid once, the rest kept: some of the receipts are printed and tell the habit."""
    book = Book()
    book.plain(20)
    for n in range(2 * LEAST):
        half = book.amount()
        book.put("in", 2 * half, printed=n % 4 == 0)
        book.put("out", half)
        book.plain(5)
    book.outcome()


def test_money_owed_moves_the_other_way():
    book = Book(level=3000)
    for _ in range(120):
        book.put("out" if book.level < 20000 else "in", debt=True)
    book.outcome()


def test_a_debt_kept_under_the_same_number_for_a_while():
    """Rows of a second series of balances are no money that came in, however well they join each other."""
    book = Book()
    book.plain(60)
    held, book.level = book.level, 700000
    for _ in range(2 * LEAST):
        book.put("out", debt=True)
    book.level = held
    book.plain(60)
    book.outcome()


def test_rows_printed_again_prove_nothing_more():
    book = _refunds(LEAST - 1)
    twice = [*book.rows, *book.rows]
    read = book.read(rows=twice)
    wrong = [seen for seen, bad in zip(read, book.wrong * 2) if bad and seen]
    assert wrong and all(came for came, *_ in wrong) and sum(asks for _, asks, _ in wrong) >= LEAST - 1
    book = _refunds()
    read = book.read(rows=[*book.rows, *book.rows])
    first, again = read[:len(book.rows)], read[len(book.rows):]
    assert all(seen[0] for seen, bad in zip(first, book.wrong) if bad)
    assert all(seen is None or seen[0] == one[0] for seen, one in zip(again, first))


def test_a_written_reversal_keeps_its_own_rule_and_is_no_proof():
    """冲正 rows that raise the balance are the reversals of their payments, and do not turn seven others."""
    book = Book()
    book.plain(20)
    for n in range(LEAST):
        paid = book.put("out")
        book.put("in", paid, wrong=True, text="冲正", later=timedelta(minutes=2))
        book.plain(4)
    for _ in range(LEAST - 1):
        book.put("in", wrong=True)
        book.plain(4)
    read = book.read()
    others = [seen for row, seen, bad in zip(book.rows, read, book.wrong) if bad and row[-1] != "冲正"]
    assert [seen[:2] for seen in others] == [ASKED] * (LEAST - 1)


def test_a_minus_beside_the_flag_keeps_its_own_rule():
    book = _refunds(LEAST - 1)
    book.plain(5)
    book.put("in", wrong=True, sign="-")
    book.plain(10)
    read = book.read()
    ways = [(row[3].startswith("-"), seen[0]) for row, seen, bad in zip(book.rows, read, book.wrong) if bad]
    assert Counter(ways) == {(False, True): LEAST - 1, (True, True): 1}


def test_a_row_without_a_balance_stays_as_written():
    book = _refunds()
    book.put("in", wrong=True, balance="")
    book.plain(20)
    read = book.read()
    ways = [(row[5] == "", seen[0]) for row, seen, bad in zip(book.rows, read, book.wrong) if bad]
    assert Counter(ways) == {(False, True): LEAST, (True, False): 1}


def test_a_zero_that_stands_for_no_balance_shows_nothing():
    """0.00 stands for a balance the bank did not print before each of these payments."""
    book = Book()
    book.plain(30)
    for _ in range(2 * LEAST):
        level = book.level
        book.put("out", balance="0.00")
        amount = book.amount()
        book.level = 0
        book.put("out", amount, balance=f"{amount:.2f}")
        book.level = level
        book.plain(5)
    book.outcome()


def test_a_refund_onto_a_balance_of_zero_stays_and_asks():
    book = Book()
    book.plain(20)
    for _ in range(LEAST):
        book.put("in", wrong=True)
        book.plain(4)
    book.put("out", book.level)
    book.put("in", wrong=True)
    book.plain(20)
    assert book.outcome() == {TURNED: LEAST, AS_WRITTEN: 1}


def test_rows_of_one_second():
    """A refund in the second of a payment: the balances leave one order, and the refund turns with the rest."""
    book = _refunds()
    book.put("out")
    book.put("in", wrong=True, later=timedelta(0))
    book.plain(20)
    assert book.outcome() == {TURNED: LEAST + 1}


@pytest.mark.parametrize("seed", range(4))
def test_dates_without_a_clock(seed):
    """Where a day has one order alone its refund turns; a row the day leaves open asks, and none is turned wrongly."""
    book = _refunds(3 * LEAST, seed=seed)
    for row in book.rows:
        row[0] = row[0][:10]
    found = book.outcome()
    assert found.get(TURNED, 0) >= LEAST and (False, False) not in found


def test_right_flags_in_any_torn_ledger_never_turn_in_silence():
    """Round amounts, and one row in ten left out: twice the next amount is missing now and then. The flag gives way
    there, and asks; of 2,700 rows one in a hundred at most."""
    turned = 0
    for seed in range(12):
        book = Book(seed)
        for _ in range(250):
            way = "in" if book.random.random() < .5 or book.level < 20000 else "out"
            book.put(way, book.random.choice((100, 200, 400, 500, 1000, 2000, 4000)), printed=book.random.random() > .1)
        gave_way = [seen for row, seen in zip(book.rows, book.read()) if seen[0] != (row[4] == "进")]
        assert all(asks for _, asks, _ in gave_way)
        turned += len(gave_way)
    assert turned <= 27


# ------------------------------------------------------------------ what the first review found

def _loan(text):
    """What is lent, 进, raises the balance of a loan, and so does its interest, 出; what is repaid, 出, lowers it."""
    book = Book(level=100000)
    for n in range(60):
        if n % 4 == 0:
            book.put("out", debt=True, text=text)
        elif book.level > 60000 and n % 2:
            book.put("out", text="转账")    # repaid: the balance falls
        else:
            book.put("in", text="转账")     # lent: it rises
    return book


@pytest.mark.parametrize("title,text", [(None, "贷款利息"), (None, "结息"), ("贷款账户明细", "转账"), ("欠款明细", "转账"),
                                        ("信用卡账单明细", "转账")])
def test_the_interest_of_a_loan_stays_paid(title, text):
    book = _loan(text)
    raw = _csv(HEADERS, book.rows)
    if title:
        raw = f"{title}\n".encode() + raw
    plan = table_import.parse(raw, suffix=".csv", _amount_sign=True, _structure_reading=True)
    assert len(plan["rows"]) == len(book.rows)
    assert all((flow["payee_account"] == A) == (row[4] == "进") for flow, row in zip(plan["rows"], book.rows))


def test_the_proof_of_some_rows_turns_no_debt_beside_them():
    book = _refunds(2 * LEAST + 2)
    proven = len(book.rows)
    held, book.level = book.level, 700000
    for _ in range(10):
        book.put("out", debt=True)
    book.level = held
    book.plain(20)
    read = book.read()
    assert not any(seen[0] for seen in read[proven:proven + 10])
    # Ten rows that fit nothing are too many beside so few: the refunds ask as well.
    assert all(seen[:2] == AS_WRITTEN for seen, bad in zip(read, book.wrong) if bad)


def test_the_proof_of_some_rows_turns_no_first_half():
    book = _refunds(LEAST + 4)
    for _ in range(10):
        half = book.amount()
        book.put("in", 2 * half, printed=False)
        for _ in range(2):
            book.put("out", half, later=timedelta(minutes=9))
        book.plain(4)
    book.outcome()


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("dates", [False, True])
def test_the_habit_is_seen_in_one_moment_and_in_either_order(newest_first, dates):
    book = Book()
    book.plain(20)
    for n in range(20):
        half = book.amount()
        book.put("in", 2 * half, printed=n % 3 == 0)
        book.put("out", half, later=timedelta(0))
        book.plain(4)
    if dates:
        for row in book.rows:
            row[0] = row[0][:10]
    places = list(range(len(book.rows)))
    book.outcome(order=places[::-1] if newest_first else places)


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("amount", [None, "看不清"])
def test_a_receipt_printed_without_its_balance_explains_the_payment(newest_first, amount):
    book = Book()
    book.plain(20)
    for _ in range(2 * LEAST):
        half = book.amount()
        book.put("in", 2 * half, balance="")
        book.rows[-1][3] = amount or book.rows[-1][3]
        book.put("out", half, later=timedelta(0))
        book.plain(4)
    places = list(range(len(book.rows)))
    read = book.read(order=places[::-1] if newest_first else places)
    assert all(seen[0] == (row[4] == "进") for row, seen in zip(book.rows, read) if seen)


def test_what_the_user_said_of_a_row_stands():
    book = _refunds(2 * LEAST)
    wrong = [at + 2 for at, bad in enumerate(book.wrong) if bad]
    said = {("table.csv", wrong[2]): "out", ("table.csv", wrong[5]): "in"}
    with table_import.region_readings(row_directions=said):
        read = book.read()
    assert [read[row - 2][0] for row in wrong] == [at != 2 for at in range(len(wrong))]
    assert not any(read[row - 2][1] for row in wrong)


def test_fees_do_not_hide_the_interest_beside_them():
    book = Book(level=100000)
    for n in range(100):
        if n % 5 == 0:
            book.put("out", debt=True, text="贷款利息" if n % 2 else "手续费")
        elif book.level > 60000 and n % 2:
            book.put("out")
        else:
            book.put("in")
    read = book.read()
    assert all(seen[0] == (row[4] == "进") for row, seen in zip(book.rows, read))


def test_a_ledger_the_user_confirmed_stands():
    book = _refunds(2 * LEAST)
    first = next(at for at, bad in enumerate(book.wrong) if bad)
    with table_import.region_readings(row_directions={("table.csv", first + 2): "out"}):
        read = book.read()
    assert not any(seen[0] for seen, bad in zip(read, book.wrong) if bad)


def test_what_the_user_said_of_a_reprint_is_said_of_the_row():
    book = _refunds(2 * LEAST)
    at = [at for at, bad in enumerate(book.wrong) if bad][2]
    with table_import.region_readings(row_directions={("table.csv", len(book.rows) + at + 2): "out"}):
        read = book.read(rows=[*book.rows, *book.rows])
    assert not read[at][0] and not (read[len(book.rows) + at] or (False,))[0]
