"""The case's second books prove which column of a new table writes the other party's account, and a book's own
original shows where a number stands. Synthetic only.

Both grew from one finding: asked on a single table, two models took a third party's or a fee account for the
other party's 22 and 48 times, and the review confirmed one, because nothing in a single table tells them apart.
The case does: a payment that also stands in a second book names its other party there; and a statement that
writes the book's second number, in a column the import left unread, ties that number to the book."""
import pytest

from app import db
from app.services.decisions import evidence_import, evidence_number, import_columns, second_book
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


# --- where a number stands in a book's own original ---------------------------------------------------------

CARD = "6217000010000001"


def test_a_number_in_an_unread_column_of_the_books_own_original_is_found_with_its_heading(client, make_case):
    case = make_case()
    # A's statement writes its card in a column the import does not read, and a note that joins both numbers.
    notes = ["", f"本账号{A}对应卡号{CARD}", "", "", ""]
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5), ("附记", notes)]), "own.csv")
    found = evidence_number.search(case, CARD, [A])
    assert found.complete and found.members == 1 and found.rows >= 5
    by_heading = {place.heading: place for place in found.places}
    assert set(by_heading) == {"查询用卡", "附记"}
    column = by_heading["查询用卡"]
    assert (column.role, column.rows, column.alone, column.with_own, column.first) == ("unread", 5, 5, 0, (2, 3, 4))
    note = by_heading["附记"]
    # In the note the number stands beside the book's own: one row, not alone.
    assert (note.rows, note.alone, note.with_own) == (1, 0, 1)
    text = evidence_number.finding(found).text
    assert "查询用卡" in text and "未登记用途" in text and "5 行写着它" in text
    # Each place has a code an answer can name, in the order of `cited`.
    listed = evidence_number.finding(found)
    assert text.count("P1：") == text.count("P2：") == 1 and len(listed.cited) == 2
    assert listed.cited[0] == (column.source_id, column.member_path, column.header_row, column.column)
    # Places, headings and counts: no other cell's text, and not the note's words.
    assert "对应卡号" not in text and NAMES[B] not in text and B not in text


def test_a_number_that_stands_only_as_the_other_party_is_reported_as_such(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID), "own.csv")
    found = evidence_number.search(case, B, [A])
    [place] = found.places
    assert (place.heading, place.role, place.rows) == ("对方账号", "other", 2)
    assert "登记为对方账号或卡号" in evidence_number.finding(found).text


def test_a_number_the_book_never_writes_is_not_found_and_a_masked_one_is_refused(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID), "own.csv")
    found = evidence_number.search(case, G, [A])
    assert found.places == () and found.complete
    assert "没有哪一格写着它" in evidence_number.finding(found).text
    with pytest.raises(evidence_number.Unavailable):
        evidence_number.search(case, "6222****0009", [A])
    # Another book's files are not read for this one.
    assert evidence_number.search(case, B, [C]).members == 0


def test_a_search_cut_by_its_row_limit_says_that_it_did_not_read_everything(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5)]), "own.csv")
    found = evidence_number.search(case, CARD, [A], row_limit=3)
    assert not found.complete and found.rows == 3
    assert "没有读全" in evidence_number.finding(found).text


def test_the_reviews_tool_takes_a_books_code_and_never_a_number(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5)]), "own.csv")
    checked = []
    tool = evidence_number.tool(case, CARD, {"B1": [A], "B2": [C]}, check=lambda: checked.append(1))
    assert tool.target_schema["properties"]["book"]["enum"] == ["B1", "B2"]
    found = tool.run({}, {"book": "B1"})
    # The question's own check runs before the originals are read and again before the answer goes back.
    assert len(checked) == 2 and found.numbers["places"] == 1 and found.numbers["as_unread"] == 1
    assert "候选账本 B1" in found.text and "查询用卡" in found.text and A not in found.text
    assert tool.run({}, {"book": "B2"}).numbers["members"] == 0
    for target in ({"book": A}, {"book": "B3"}, {}, {"book": "B1", "number": G}):
        with pytest.raises(evidence_number.Unavailable):
            tool.run({}, target)
    with pytest.raises(ValueError):
        evidence_number.tool(case, CARD, {A: [A]})


def test_a_question_that_is_withdrawn_while_the_originals_are_read_returns_nothing(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5)]), "own.csv")
    calls = []

    def check():
        calls.append(1)
        if len(calls) == 2:
            raise evidence_number.Unavailable("stale")

    with pytest.raises(evidence_number.Unavailable):
        evidence_number.tool(case, CARD, {"B1": [A]}, check=check).run({}, {"book": "B1"})


def test_the_import_question_states_the_two_counts_of_the_second_books():
    line = import_columns.second_book_line(7, {"rows": 5, "parties": 4})
    assert "第7列有5行" in line and "4个不同的对方" in line and "不能单独认定" in line
    for counted in ({"rows": 3, "parties": 4}, {"rows": -1, "parties": 0}, {"rows": "5", "parties": 4}):
        with pytest.raises(ValueError):
            import_columns.second_book_line(7, counted)


def test_the_counts_are_part_of_the_question_and_of_its_digest():
    Column = import_columns.Column
    columns = [Column(1, "交易时间", ("2026-03-01 10:00:00",), "trade_time"), Column(2, "往来号码", (B,), None)]
    options = dict(header_row=1, sample_rows=[2])
    plain = import_columns.column_material(2, columns, ["counter_account"], **options)
    counted = import_columns.column_material(2, columns, ["counter_account"], second_book={"rows": 5, "parties": 4},
                                             **options)
    assert plain.text in counted.text and "本案其他账本核对" in counted.text and "本案其他账本核对" not in plain.text
    assert counted.sha256 != plain.sha256 and counted.options == plain.options
    # Only the present question may carry them.
    with pytest.raises(ValueError):
        import_columns.column_material(2, columns, ["counter_account"], second_book={"rows": 5, "parties": 4},
                                       version=import_columns.EXPANDED_COLUMN_VERSION, **options)
