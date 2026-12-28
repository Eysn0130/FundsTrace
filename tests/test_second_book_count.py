"""The case's second books prove which column of a new table writes the other party's account. Synthetic only.

Both grew from one finding: asked on a single table, two models took a third party's or a fee account for the
other party's 22 and 48 times, and the review confirmed one, because nothing in a single table tells them apart.
The case does: a payment that also stands in a second book names its other party there; and a statement that
writes the book's second number, in a column the import left unread, ties that number to the book."""
import pytest

from app import db
from app.services.decisions import evidence_import, second_book
from test_proven_destinations import A, B, C, D, E, NAMES, imported

G = "6222000090000009"  # a guarantor: never the other party
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,摘要,交易流水号"


def _book(own, rows, extra=()):
    """A statement of `own`: rows of (clock, other party, way, amount, serial)."""
    lines = [HEAD + "".join("," + heading for heading, _ in extra)]
    for at, (clock, counter, way, amount, serial) in enumerate(rows):
        cells = [clock, own, NAMES[own], counter, NAMES.get(counter, ""), way, amount, "CNY", "转账", serial]
        lines.append(",".join(cells + [values[at] for _, values in extra]))
    return ("\n".join(lines) + "\n").encode()


# A paid B, C, D and E; each of them booked the receipt a few seconds later under the same posting number.
PAID = [("2026-03-01 10:00:00", B, "付", "100.00", "S0001"), ("2026-03-02 10:00:00", C, "付", "200.00", "S0002"),
        ("2026-03-03 10:00:00", D, "付", "300.00", "S0003"), ("2026-03-04 10:00:00", E, "付", "400.00", "S0004"),
        ("2026-03-05 10:00:00", B, "付", "500.00", "S0005")]


def _second_books(client, case, *, late=None, twice=None):
    for own in (B, C, D, E):
        rows = [(clock[:-2] + ("05" if serial != late else "59"), A, "收", amount, serial)
                for clock, counter, _way, amount, serial in PAID if counter == own]
        if late is not None:
            rows = [(clock.replace("10:00:59", "10:09:59"), *rest) for clock, *rest in rows]
        if twice is not None and any(row[4] == twice for row in rows):
            # Booked a second time one second later: two rows there carry the number and the amount.
            rows += [(clock[:-2] + "06", *rest) for clock, *rest in rows if rest[3] == twice]
        imported(client, case, _book(own, rows), f"second-{own[-4:]}.csv")


def _region(columns):
    """The new table of A as the import holds it before it is booked: every column decided but the asked ones."""
    headings = {1: "交易时间", 2: "本方账号", 3: "收付标志", 4: "交易金额", 5: "交易币种", 6: "交易流水号"}
    decided = {1: "trade_time", 2: "self_account", 3: "direction", 4: "amount", 5: "currency", 6: "trade_no"}
    rows = []
    for at, (clock, counter, way, amount, serial) in enumerate(PAID, 2):
        cells = {1: clock, 2: A, 3: way, 4: amount, 5: "CNY", 6: serial}
        for column, (heading, values) in enumerate(columns, 7):
            headings[column] = heading
            cells[column] = values[at - 2]
        rows.append((at, cells))
    return evidence_import.region("新表.csv", 1, headings, rows, decided=decided)


OTHER = ("往来号码", [B, C, D, E, B])
GUARANTOR = ("作保号码", [G] * 5)


def test_the_other_partys_column_is_proved_by_the_second_books_and_a_guarantors_column_is_not(client, make_case):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER, GUARANTOR])
    found = second_book.count(case, region, 7)
    assert (found.proved, found.parties, found.books, found.against, found.partial) == (5, 4, 4, 0, 0)
    assert found.rows == (2, 3, 4, 5, 6) and found.against_rows == ()
    guarantor = second_book.count(case, region, 8)
    # Every row has its partner, and the guarantor's number is none of theirs.
    assert (guarantor.proved, guarantor.against, guarantor.against_rows) == (0, 5, (2, 3, 4, 5, 6))
    # The same case gives the same digest again; another column gives another.
    assert found.digest == second_book.count(case, region, 7).digest != guarantor.digest
    assert len(found.digest) == 64


def test_cells_that_are_no_full_number_count_neither_way(client, make_case):
    case = make_case()
    _second_books(client, case)
    masked = ("往来号码", [B, "6222****0003", "", "转账", B[:5]])
    found = second_book.count(case, _region([masked]), 7)
    assert (found.proved, found.against, found.partial, found.rows) == (1, 0, 4, (2,))


def test_a_partner_needs_the_same_number_amount_and_way_within_the_tolerance_and_must_be_the_only_one(client, make_case):
    # The receipt of S0002 was booked ten minutes later: no partner. The other rows still count.
    case = make_case()
    _second_books(client, case, late="S0002")
    found = second_book.count(case, _region([OTHER]), 7)
    assert (found.proved, found.rows, found.against) == (4, (2, 4, 5, 6), 0)
    # A second row with the same number and amount in the second book: which is the partner cannot be told.
    case = make_case("Synthetic case two")
    _second_books(client, case, twice="S0003")
    found = second_book.count(case, _region([OTHER]), 7)
    assert found.rows == (2, 3, 5, 6)


def test_a_row_that_does_not_read_is_neither_proved_nor_against(client, make_case):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER])
    cells = {column: list(values) for column, values in region.cells.items()}
    cells[4][0], cells[1][1], cells[6][2] = "不详", "某日", ""  # an amount, a time and a posting number that say nothing
    region = region._replace(cells={column: tuple(values) for column, values in cells.items()})
    found = second_book.count(case, region, 7)
    assert (found.proved, found.rows, found.against, found.partial) == (2, (5, 6), 0, 0)


@pytest.mark.parametrize("dropped", ["trade_no", "trade_time", "amount"])
def test_without_a_decided_posting_number_time_or_amount_nothing_is_counted(client, make_case, dropped):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER])
    region = region._replace(decided={column: field for column, field in region.decided.items() if field != dropped})
    assert second_book.count(case, region, 7) is None


def test_a_case_without_a_second_book_proves_nothing_and_says_so_with_zeros(client, make_case):
    case = make_case()
    found = second_book.count(case, _region([OTHER]), 7)
    assert (found.proved, found.parties, found.books, found.against, found.partial) == (0, 0, 0, 0, 0)


def test_a_card_is_the_books_number_through_the_cases_register(client, make_case):
    # The new table writes B's card; B's own book is kept under its account. The register ties the two.
    case = make_case()
    _second_books(client, case)
    card = "6217000020000002"
    db.q("insert into resolution_subject_aliases(case_id,raw_account,account) values (?,?,?)", [case, card, B])
    registered = db.q_raw("select account from effective_account_subjects where case_id=? and raw_account=?", [case, card])
    assert [row["account"] for row in registered] == [B]
    found = second_book.count(case, _region([("往来号码", [card, C, D, E, card])]), 7)
    assert (found.proved, found.parties, found.against) == (5, 4, 0)
    # Without the register the same card is someone else's number: two rows against.
    db.q("delete from resolution_subject_aliases where case_id=? and raw_account=?", [case, card])
    found = second_book.count(case, _region([("往来号码", [card, C, D, E, card])]), 7)
    assert (found.proved, found.against, found.against_rows) == (3, 2, (2, 6))


# --- what keeps a wrong row from being a partner ------------------------------------------------------------

def test_an_unsigned_amount_without_a_decided_direction_names_no_movement(client, make_case):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER])
    region = region._replace(decided={column: field for column, field in region.decided.items() if field != "direction"})
    assert second_book.partners(case, region) is None and second_book.count(case, region, 7) is None


@pytest.mark.parametrize("serial", ["-", "0", "000000", "12345", "无", ""])
def test_a_posting_number_the_pairing_rule_does_not_take_finds_no_partner(client, make_case, serial):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER])
    cells = {column: list(values) for column, values in region.cells.items()}
    cells[6] = [serial] * 5
    found = second_book.count(case, region._replace(cells={column: tuple(values) for column, values in cells.items()}), 7)
    assert (found.proved, found.against, found.partial) == (0, 0, 0)


def test_a_number_written_on_several_rows_of_the_table_is_a_batchs_and_finds_no_partner(client, make_case):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER])
    cells = {column: list(values) for column, values in region.cells.items()}
    cells[6][1] = cells[6][2] = "S0001"  # three rows carry the first row's number
    found = second_book.count(case, region._replace(cells={column: tuple(values) for column, values in cells.items()}), 7)
    assert found.rows == (5, 6)


def test_the_tables_own_book_already_in_the_case_is_never_its_partner(client, make_case):
    # A's earlier statement is in the case and writes the same payments. A reversal there has the opposite way of
    # the payment it undoes: it must not pass for the other party's receipt.
    case = make_case()
    rows = [*PAID, ("2026-03-01 10:00:30", B, "收", "100.00", "S0001")]
    imported(client, case, _book(A, rows), "own-earlier.csv")
    found = second_book.count(case, _region([("本户号码", [A] * 5)]), 7)
    assert (found.proved, found.against, found.partial) == (0, 0, 0)
    # The same where the earlier statement stands under the card and the register ties card and account.
    case = make_case("Synthetic case card")
    card = "6217000010000001"
    NAMES[card] = NAMES[A]
    imported(client, case, _book(card, rows), "own-card.csv")
    db.q("insert into resolution_subject_aliases(case_id,raw_account,account) values (?,?,?)", [case, card, A])
    found = second_book.count(case, _region([("本户号码", [card] * 5)]), 7)
    assert (found.proved, found.against, found.partial) == (0, 0, 0)


def test_second_books_of_another_case_prove_nothing(client, make_case):
    other = make_case("Synthetic other case")
    _second_books(client, other)
    case = make_case()
    found = second_book.count(case, _region([OTHER]), 7)
    assert (found.proved, found.against, found.partial) == (0, 0, 0)


def test_a_payment_of_another_amount_way_or_currency_is_no_partner(client, make_case):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER])
    cells = {column: list(values) for column, values in region.cells.items()}
    cells[4][0], cells[3][1], cells[5][2] = "100.01", "收", "美元"
    found = second_book.count(case, region._replace(cells={column: tuple(values) for column, values in cells.items()}), 7)
    assert found.rows == (5, 6) and found.against == 0


def test_the_digest_names_the_column_and_changes_with_the_register(client, make_case):
    case = make_case()
    _second_books(client, case)
    region = _region([OTHER, ("往来号码二", [B, C, D, E, B])])
    first, second = second_book.count(case, region, 7), second_book.count(case, region, 8)
    assert first.rows == second.rows and first.digest != second.digest
    db.q("insert into resolution_subject_aliases(case_id,raw_account,account) values (?,?,?)", [case, C, B])
    assert second_book.count(case, region, 7).digest != first.digest
