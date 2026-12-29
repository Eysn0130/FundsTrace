"""Which rows of a table are payments the case already holds, told by the number each row writes. No model, no write.

Two questions of the import use this: whose number an unread heading names (``PARTY``), and whether a list without
another party holds books (``BOOK``) or the other side of one book (``OTHER``). The answer comes from outside, from
the words; it only says how a row's payment would have to look. Each row is then settled alone: it is joined to the
one payment that stands alone and in full in the whole statement of its number. No row speaks for another, no share
of rows proves a column, and a row that is not joined adds nothing and says why.

The same sum near the same day is no proof of the same payment: an agent passes it on, a head account refills a fee,
wages return. So the sum must stand alone, both ways, for ``NEAR`` days in the table and in the statement, a blank
other party tells nothing, and what a third book writes never proves, it can only take the proof away.

A row is (day, number, amount, way); a statement holds the same with the number of its other party, "" where it names
none. ``whole`` holds the (number, day) pairs around which the number's statement is whole for ``NEAR`` days.
"""
from collections import Counter
from typing import NamedTuple

PARTY, BOOK, OTHER = "PARTY", "BOOK", "OTHER"
NEAR = 3  # days between the date a table gives and the bank's booking, a weekend included
JOINED = "joined"
NO_STATEMENT, OWN_NUMBER, MISSING, SEVERAL, TURNED, UNNAMED, ANOTHER, ELSEWHERE = (
    "no_whole_statement", "number_of_the_book", "payment_missing", "sum_not_alone", "other_way", "party_not_written",
    "party_is_another", "shown_in_another_book")
_TURN = {"in": "out", "out": "in"}


class Row(NamedTuple):
    state: str
    place: tuple | None = None  # (number, position in its statement) of the payment a joined row is


def _near(one, other):
    gap = one - other
    return abs(getattr(gap, "days", gap)) <= NEAR


def _alone(rows):
    """Whether each row's sum stands once in the table near its day, whatever its number and way."""
    by_amount = {}
    for at, row in enumerate(rows):
        by_amount.setdefault(row[2], []).append(at)
    return [sum(_near(rows[other][0], row[0]) for other in by_amount[row[2]]) == 1 for row in rows]


def _alone_with_number(rows):
    by_payment = {}
    for at, row in enumerate(rows):
        by_payment.setdefault((row[1], row[2]), []).append(at)
    return [sum(_near(rows[other][0], row[0]) for other in by_payment[row[1], row[2]]) == 1 for row in rows]


def join(rows, statements, whole, answer, *, book=None, company=None):
    """One ``Row`` for each row of the table, read as ``answer`` says.

    ``book`` is the account the table belongs to (``PARTY``), ``company`` the number a list names above itself, if
    any (``OTHER``). ``rows`` are all payments of the table: a second equal one makes the first unclear."""
    if answer not in (PARTY, BOOK, OTHER) or (answer == PARTY) != (book is not None):
        raise ValueError("a heading's number needs the table's own book, a list has none")
    # In one book two equal sums cannot be told apart, whomever they went to; in a list each number is asked alone.
    alone = _alone(rows) if answer == PARTY else _alone_with_number(rows)
    found = [_row(row, statements, whole, answer, book) if single or not row[1] else Row(SEVERAL) for row, single in zip(rows, alone)]
    if answer == OTHER:
        # The list has one other side: the rows must name one and the same book, the one above the list if it names one.
        parties = {statements[place[0]][place[1]][1] for state, place in found if state == JOINED}
        if len(parties) > 1 or company and parties - {company}:
            found = [Row(ANOTHER) if state == JOINED and (len(parties) > 1 or company) else Row(state, place) for state, place in found]
    return found


def _row(row, statements, whole, answer, book):
    day, number, amount, way = row
    if number and number == book:
        return Row(OWN_NUMBER)
    if not number or (number, day) not in whole:
        return Row(NO_STATEMENT)
    statement = statements.get(number, ())
    near = [at for at, line in enumerate(statement) if line[2] == amount and _near(line[0], day)]
    if not near:
        return Row(MISSING)
    if len(near) > 1:
        return Row(SEVERAL)
    [at] = near
    _, party, _, booked = statement[at]
    if booked != (way if answer == BOOK else _TURN[way]):
        return Row(TURNED)
    if answer == BOOK:
        return Row(JOINED, (number, at))
    if not party:
        return Row(UNNAMED)
    if answer == PARTY:
        if party != book:
            return Row(ANOTHER)
        if any(line[1] == book and line[2] == amount and line[3] == booked and _near(line[0], day)
               for name, lines in statements.items() if name not in (number, book) for line in lines):
            return Row(ELSEWHERE)
    return Row(JOINED, (number, at))


def counts(found):
    return Counter(row.state for row in found)
