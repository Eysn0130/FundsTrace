"""What the statements of a case say about a column of numbers. Pure facts, no model and no write.

Two questions of the import share these facts: whose number a heading names (``party``), and whether a list without
another party holds the books themselves or the other side of one book (``listed``). Each answer names the fact that
would be different if it were wrong, and is ``PROVED`` or ``SUPPORTED`` only where the statements show that fact.
``SUPPORTED`` never settles anything by itself. For the heading the proof in force is ``import_party_proof``, which needs a
shared posting number; ``party`` studies payments without one. Nothing calls this module yet: a question type has to pass its
sealed test first.

A row is (day, number, amount, way), amounts as Decimal; a statement is the same with the number of its other party,
"" where it names none. The caller hands over only statements it knows to be whole for the days asked: a row that is
missing speaks against an answer, so a statement with a gap would speak wrongly.
"""
from collections import Counter, namedtuple

PROVED, SUPPORTED, AGAINST, NOTHING = "proved", "supported", "against", "nothing"
PARTY, BOOK, OTHER = "PARTY", "BOOK", "OTHER"
Finding = namedtuple("Finding", "grade answer facts")
_TURNED = {"in": "out", "out": "in"}


def _ways(statement, day, amount):
    return {row[3] for row in statement if row[0] == day and row[2] == amount}


def party(book, rows, statements, holders):
    """Whether the numbers beside the payments of ``book`` are their other side.

    ``holders`` maps a number to its holder as far as the case knows it. A number of the same holder, an agent who
    passes the money on and a chance payment of the amount all show the payment in the number's statement as well."""
    facts = Counter()
    numbers, amounts = set(), set()
    for day, number, amount, way in rows:
        if not number or number not in statements or number == book:
            facts["unchecked" if number != book else "names_the_book"] += 1
            continue
        met = [row for row in statements[number] if row[0] == day and row[2] == amount]
        opposite = [row for row in met if row[3] == _TURNED[way]]
        facts["found" if opposite else "missing"] += 1
        if opposite:
            numbers.add(number)
            amounts.add(amount)
            facts["names_another"] += all(row[1] not in ("", book) for row in opposite)
            facts["passed_on"] += any(row[3] == way for row in met)
            facts["several"] += len(opposite) > 1
    facts["numbers"], facts["amounts"] = len(numbers), len(amounts)
    ours = holders.get(book)
    facts["same_holder"] = sum(bool(ours) and holders.get(number) == ours for number in numbers)
    facts["strangers"] = sum(bool(ours and holders.get(number)) and holders[number] != ours for number in numbers)
    if any(facts[name] for name in ("missing", "names_another", "passed_on", "same_holder", "names_the_book")):
        return Finding(AGAINST, None, facts)
    # One amount, however often, may be the fee or wage that many a statement holds.
    if facts["amounts"] < 2:
        return Finding(NOTHING, None, facts)
    if facts["numbers"] >= 2 and facts["found"] >= 3 and not facts["several"]:
        return Finding(PROVED, PARTY, facts)
    # One number may be the holder's own second account: only a known, different holder tells.
    if facts["numbers"] >= 2 or facts["strangers"] == facts["numbers"]:
        return Finding(SUPPORTED, PARTY, facts)
    return Finding(NOTHING, None, facts)


def listed(rows, statements, company=None):
    """Whether the numbers of a list that names no other party are books, or the other side of one book.

    ``company`` is the number the list itself names above the table, if any. The way of the payment in a second
    statement decides: as the list has it, the number is the book; turned, it is the other side. A row that fits
    both ways, as one paid back on the same day, tells nothing and speaks against nothing."""
    numbers = {row[1] for row in rows}
    alike = Counter((day, number, amount) for day, number, amount, _ in rows)
    written = set(rows)
    book, other = set(), set()
    facts = Counter()
    carried = {}
    for at, (day, number, amount, way) in enumerate(rows):
        if number in statements and alike[day, number, amount] == 1:
            ways = _ways(statements[number], day, amount)
            if ways == {way}:
                book.add(at)
            elif ways == {_TURNED[way]}:
                other.add(at)
                facts["names_company"] += bool(company) and any(
                    row[0] == day and row[2] == amount and row[1] == company for row in statements[number])
            elif ways:
                facts["both_ways"] += 1
        if (day, number, amount, _TURNED[way]) in written:
            continue
        for name, statement in statements.items():
            if name == number:
                continue
            ways = {row[3] for row in statement if row[0] == day and row[2] == amount and row[1] == number}
            if ways == {way}:
                other.add(at)
                if name not in numbers:
                    carried.setdefault(name, set()).add(number)
            elif ways == {_TURNED[way]}:
                book.add(at)
                facts["both_statements"] += number in statements and _ways(statements[number], day, amount) == {way}
    facts["book"], facts["other"] = len(book), len(other)
    facts["carried"] = max(map(len, carried.values()), default=0)
    if book and other:
        return Finding(AGAINST, None, facts)
    if not book and not other:
        return Finding(NOTHING, None, facts)
    answer, rows_told = (BOOK, book) if book else (OTHER, other)
    if len(rows_told) >= 3 and len({rows[at][1] for at in rows_told}) >= 2:
        return Finding(PROVED, answer, facts)
    if answer == OTHER and (facts["names_company"] or facts["carried"] >= 2) or answer == BOOK and facts["both_statements"] and not (
            company and any(row[1] == company for number in numbers for row in statements.get(number, ()))):
        return Finding(SUPPORTED, answer, facts)
    return Finding(NOTHING, None, facts)
