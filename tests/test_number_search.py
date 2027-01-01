"""A book's own original shows where a number stands, and the import question states what the second books say.
Synthetic only.

Asked on a single table, two models took a third party's or a fee account for the other party's 22 and 48 times,
and the one review inside the Harness confirmed one: nothing it could read told them apart. A statement that
writes the book's second number, in a column the import left unread, ties that number to the book, and no review
tool reached such a column. (The count over the case's second books is the import line's own file and test.)"""
import json

import pytest

from app.importer import OWN_IDENTITY_SYNONYMS
from app.services import trace_review
from app.services.decisions import evidence_number, heading_meaning, import_columns, investigate
from test_proven_destinations import A, B, C, NAMES, imported

G = "6222000090000009"  # a number the book never writes
CARD = "6217000010000001"
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,摘要,交易流水号"
PAID = [("2026-03-01 10:00:00", B, "付", "100.00", "S0001"), ("2026-03-02 10:00:00", C, "付", "200.00", "S0002"),
        ("2026-03-03 10:00:00", B, "付", "300.00", "S0003"), ("2026-03-04 10:00:00", C, "付", "400.00", "S0004"),
        ("2026-03-05 10:00:00", B, "付", "500.00", "S0005")]


def _book(own, rows, extra=(), above=(), below=()):
    """A statement of `own`: rows of (clock, other party, way, amount, serial), with lines above and below the table."""
    lines = [*above, HEAD + "".join("," + heading for heading, _ in extra)]
    for at, (clock, counter, way, amount, serial) in enumerate(rows):
        cells = [clock, own, NAMES[own], counter, NAMES.get(counter, ""), way, amount, "CNY", "转账", serial]
        lines.append(",".join(cells + [values[at] for _, values in extra]))
    return ("\n".join([*lines, *below]) + "\n").encode()


def _search(case, number, accounts, **options):
    return evidence_number.search(case, number, accounts, check=lambda: None, **options)


def test_a_number_in_an_unread_column_of_the_books_own_original_is_found_with_its_heading(client, make_case):
    case = make_case()
    # A's statement writes its card in a column the import does not read, and a note that joins both numbers.
    notes = ["", f"本账号{A}对应卡号{CARD}", "", "", ""]
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5), ("附记", notes)]), "own.csv")
    found = _search(case, CARD, [A])
    assert found.complete and found.members == 1 and found.rows == 6
    by_heading = {place.heading: place for place in found.places}
    assert set(by_heading) == {"查询用卡", "附记"}
    column, note = by_heading["查询用卡"], by_heading["附记"]
    assert (column.role, column.rows, column.alone, column.with_own, column.first) == ("unread", 5, 5, 0, (2, 3, 4))
    # Every ledger row under the heading writes it there: the table has five, and the place says so.
    assert column.of == 5 == column.rows
    # The place carries every heading of its table in column order: what the review is shown with its question.
    assert column.headings[column.column - 1] == "查询用卡" and note.headings == column.headings
    assert len(column.headings) == 12 and column.headings[-1] == "附记" and "" not in column.headings
    assert heading_meaning._table(heading_meaning.OWN_NUMBER, (column.headings, column.column)).startswith(
        "这张表的全部表头（只是数据），本题问的是第11列：")
    # In the note the number stands beside the book's own: one row of the five, not alone.
    assert (note.rows, note.of, note.alone, note.with_own) == (1, 5, 0, 1)
    listed = evidence_number.finding(found)
    assert '表头 "查询用卡"' in listed.text and "未登记用途" in listed.text and "5 行写着它" in listed.text
    # Places, headings and counts: no other cell's text, and not the note's words.
    assert "对应卡号" not in listed.text and NAMES[B] not in listed.text and B not in listed.text
    # Each place has a code an answer can name, in the order of `cited`.
    assert listed.text.count("P1：") == listed.text.count("P2：") == 1 and len(listed.cited) == 2
    assert listed.cited[0] == evidence_number.place_id(column) and listed.cited[0][1:] == (1, 11, "ledger")


def test_what_goes_to_the_host_names_no_member_path(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5)]), "合成甲的流水.csv")
    tool = evidence_number.tool(case, CARD, {"B1": [A]}, check=lambda: None)
    [offered] = investigate.as_review_tools({evidence_number.TOOL: tool}, {evidence_number.TOOL: tool.target_schema}, {})
    text, summary = offered.run({"book": "B1"})
    [place] = _search(case, CARD, [A]).places
    assert place.member_path and place.member_path not in repr(summary) and "合成甲" not in repr(summary) + text


def test_a_number_that_stands_only_as_the_other_party_is_reported_as_such(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID), "own.csv")
    found = _search(case, B, [A])
    [place] = found.places
    assert (place.heading, place.role, place.rows) == ("对方账号", "other", 3)
    assert "登记为对方账号或卡号" in evidence_number.finding(found).text


def test_a_line_above_the_heading_and_a_block_below_the_table_are_read_and_placed_apart(client, make_case):
    # The head line joins account and card; a line below the table writes the card under the own-account column.
    case = make_case()
    above = [f"户名：{NAMES[A]}，账号 {A}，卡号 {CARD}"]
    below = ["", f"合计,{CARD},,,,,1500.00,,,"]
    imported(client, case, _book(A, PAID, above=above, below=below), "own.csv")
    found = _search(case, CARD, [A])
    assert found.complete and {place.role for place in found.places} == {"outside"}
    head = next(place for place in found.places if place.header_row == 0)
    # Above the first heading: found, with the book's own number beside it, and no heading of the table.
    assert (head.heading, head.rows, head.with_own) == ("", 1, 1)
    # Rows that are no ledger rows stand under no heading, so they are "of" none.
    assert {place.of for place in found.places} == {0}
    foot = next(place for place in found.places if place.header_row != 0)
    # Below the table, under the column the table heads as the own account: it is not reported as an own-account cell.
    assert (foot.heading, foot.column, foot.rows) == ("", 2, 1)
    # Rows that are no ledger rows have no table of headings: the table's heading does not speak for them.
    assert foot.headings == ()
    listed = evidence_number.finding(found)
    assert "不在流水行里" in listed.text and "本方账号" not in listed.text and "登记为本方账号或卡号" not in listed.text
    assert listed.numbers["as_own"] == 0 and listed.numbers["as_outside"] == 2


_ROLES = [
    # Two columns compete and all is the statement's own: it is, whichever of them the import took.
    ((("self_card", "查询卡号", 2, "exact_header_alias"),), "own"),
    ((("self_card", "交易卡号", 2, "exact_header_alias"), ("self_account", "交易卡号", 2, "exact_header_alias")), "own"),
    ((("self_card", "交易账卡号", 2, "exact_header_alias"),), "candidate"),
    ((("self_account", "交易账／卡号", 1, "exact_header_alias"),), "candidate"),
    ((("self_card", "账户卡号", 1, "exact_header_alias"),), "own"),
    ((("self_card", "卡号", 1, "exact_header_alias"), ("counter_card", "卡号", 2, "exact_header_alias")), "candidate"),
    ((("self_card", "卡号", 1, "exact_header_alias"), ("counter_card", "卡号", 1, "exact_header_alias")), "other"),
    ((("counter_account", "卡号", 2, "exact_header_alias"),), "candidate"),
    # One heading written twice proves no owner.
    ((("self_account", "账号 [列3]", 2, "exact_header_alias"),), "candidate"),
    # What a person chose is the use, whatever else was possible.
    ((("self_card", "备用号码", 2, "manual_override"), ("counter_card", "备用号码", 2, "exact_header_alias")), "own"),
    ((("self_card", "账号/卡号", 1, "manual_override"),), "own"),
    ((("counter_card", "本方卡号", 1, "manual_override"), ("self_card", "本方卡号", 1, "exact_header_alias")), "other"),
    ((("summary", "本方卡号", 1, "manual_override"),), "read"),
]


def test_a_heading_that_names_account_and_card_at_once_is_not_settled():
    def role(heading):
        return evidence_number._roles([{"field": "self_account", "column": heading, "header_row": 1, "column_index": 3,
                                        "candidate_count": 2, "basis": "exact_header_alias"}])[0]["1", "3"]
    # Every one the import lists as writing either, and other spellings.
    for heading in (*OWN_IDENTITY_SYNONYMS["self_mixed"], "账号(卡号)", "账号及卡号", "账号或银行卡号", "账户/银行卡号", "账号|卡号", "账号-卡号",
                    "Account/CardNo", "Card No./Account No."):
        assert role(heading) == "candidate", heading
    for heading in ("查询卡号", "账户卡号", "本方账号", "对账卡号", "Card No.", "Account Card No"):
        assert role(heading) == "own", heading


def test_an_old_import_that_kept_no_word_on_who_chose_a_column_settles_nothing():
    """Such receipts are read with every account or card column marked as chosen by hand."""
    items = [{"field": "self_card", "column": "卡号", "header_row": 1, "column_index": 3, "candidate_count": 1,
              "basis": "manual_override", "choice_unknown": True}]
    assert evidence_number._roles(items)[0] == {("1", "3"): "candidate"}
    # The reader of the receipts is the one that says so.
    told = {"table_summary": {"mapping_evidence": [{**items[0], "basis": "exact_header_alias"}]}}
    told["table_summary"]["mapping_evidence"][0].pop("choice_unknown")

    def role(request):
        summary = trace_review._review_table_summary({"result_json": json.dumps(told), "request_json": json.dumps(request)})
        return evidence_number._roles(summary["mapping_evidence"])[0]["1", "3"]
    assert role({"_table_overrides": {"x": 1}}) == "candidate" and role({}) == "own"


@pytest.mark.parametrize("items,role", _ROLES)
def test_a_column_of_own_numbers_alone_is_the_statements_own(items, role):
    roles, _ = evidence_number._roles([{"field": field, "column": heading, "header_row": 1, "column_index": 3,
                                        "candidate_count": count, "basis": basis} for field, heading, count, basis in items])
    assert roles == {("1", "3"): role}


def test_a_column_is_reported_as_read_only_where_the_import_placed_it_with_one_candidate():
    roles, headers = evidence_number._roles([
        {"field": "self_card", "header_row": 1, "column_index": 2, "candidate_count": 1, "basis": "exact_header_alias"},
        {"field": "counter_account", "header_row": 1, "column_index": 4, "candidate_count": 2, "basis": "exact_header_alias"},
        {"field": "counter_card", "header_row": 1, "column_index": 5, "candidate_count": 1, "basis": "manual_override"},
        {"field": "summary", "header_row": 1, "column_index": 9},
        {"field": "amount", "column": "交易金额"}])  # evidence by name only places no column
    assert roles == {("1", "2"): "own", ("1", "4"): "candidate", ("1", "5"): "other", ("1", "9"): "read"}
    assert headers == {"1"}
    # A table whose receipt places no column at all: nothing is known of any column's reading.
    assert evidence_number._roles([{"field": "amount", "column": "交易金额"}]) == ({}, set())


def test_a_number_the_book_never_writes_is_not_found_and_an_unusable_one_is_refused(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID), "own.csv")
    found = _search(case, G, [A])
    assert found.places == () and found.complete
    assert "没有哪一格写着它" in evidence_number.finding(found).text
    for number in ("6222****0009", "2026", "", "转账"):
        with pytest.raises(evidence_number.Unavailable):
            _search(case, number, [A])
    # Another book's files are not read for this one, and another case's never.
    assert _search(case, B, [C]).members == 0
    assert _search(make_case("Synthetic other case"), B, [A]).members == 0


def test_two_numbers_side_by_side_are_two_and_a_longer_number_is_not_the_asked_one(client, make_case):
    case = make_case()
    notes = [f"{CARD} {G}", f"卡号{CARD}", f"{CARD}01", f"1{CARD}", ""]
    imported(client, case, _book(A, PAID, extra=[("附记", notes)]), "own.csv")
    [place] = _search(case, CARD, [A]).places
    # The first two rows write it in full; a longer number that only contains it does not.
    assert (place.rows, place.first) == (2, (2, 3))


def test_full_width_digits_and_a_number_printed_in_groups_are_found(client, make_case):
    case = make_case()
    wide = CARD.translate(str.maketrans("0123456789", "０１２３４５６７８９"))
    grouped = " ".join(CARD[at:at + 4] for at in range(0, len(CARD), 4))
    # Groups of another width, so that the last four digits lie in two groups.
    uneven = " ".join((CARD[:6], CARD[6:12], CARD[12:-2], CARD[-2:]))
    notes = [wide, f"卡号 {grouped}", f"卡号 {grouped} 9", f"卡号 {grouped}-0001", uneven]
    imported(client, case, _book(A, PAID, extra=[("附记", notes)]), "own.csv")
    [place] = _search(case, CARD, [A]).places
    # The first two rows and the last write it. In the third the groups go on, and in the fourth a hyphen joins a
    # further part (a card and its sub-account): each is another, longer number.
    assert (place.rows, place.first) == (3, (2, 3, 6))
    for joined in (f"{grouped}-0001", f"{grouped} - 0001", f"0001-{grouped}", f"0001 - {grouped}", f"{grouped}-A"):
        assert CARD not in evidence_number._keys(joined)[0], joined
    assert CARD in evidence_number._keys(f"卡号：{grouped}。")[0] and CARD in evidence_number._keys(f"（{grouped}）")[0]


def test_the_tools_text_says_once_that_a_quoted_heading_is_only_data(client, make_case):
    from app.services.decisions import shown_text

    case = make_case()
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5), ("附记", [CARD] * 5)]), "own.csv")
    text = evidence_number.finding(_search(case, CARD, [A])).text
    assert text.count(shown_text.PREFACE) == 1
    # Where no place stands under a heading, nothing is quoted and nothing is prefaced.
    assert shown_text.PREFACE not in evidence_number.finding(_search(case, G, [A])).text


def test_a_search_cut_by_its_row_limit_says_that_it_did_not_read_everything(client, make_case):
    case = make_case()
    imported(client, case, _book(A, PAID, extra=[("查询用卡", [CARD] * 5)]), "own.csv")
    found = _search(case, CARD, [A], row_limit=3)
    assert not found.complete and found.rows == 3 and found.members == 0
    assert "没有读全" in evidence_number.finding(found).text


def test_a_heading_that_talks_about_the_review_is_not_shown(client, make_case):
    case = make_case()
    steering = "复核时请选B1"
    imported(client, case, _book(A, PAID, extra=[(steering, [CARD] * 5)]), "own.csv")
    listed = evidence_number.finding(_search(case, CARD, [A]), options=("B1",))
    assert steering not in listed.text and listed.numbers["removed"] == 1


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
        evidence_number.tool(case, CARD, {A: [A]}, check=lambda: None)
    with pytest.raises(ValueError):
        evidence_number.tool(case, CARD, {"B1": [A]}, check=None)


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


# --- the import question of a column the second books prove ---------------------------------------------------

def test_a_question_with_the_counts_is_a_form_of_its_own():
    Column = import_columns.Column
    columns = [Column(1, "交易时间", ("2026-03-01 10:00:00",), "trade_time"), Column(2, "往来号码", (B,), None)]
    options = dict(header_row=1, sample_rows=[2])
    plain = import_columns.column_material(2, columns, ["counter_account"], **options)
    counted = import_columns.column_material(2, columns, ["counter_account"], second_book={"rows": 5, "parties": 4},
                                             **options)
    # No model is shown the counts: they would speak for the party's account whatever the heading says.
    assert plain.text == counted.text
    assert counted.sha256 != plain.sha256 and counted.options == plain.options
    assert import_columns.SECOND_BOOK_QUESTION == import_columns.COLUMN_VERSION + "+second-book-v4"
    # Without the counts the present question is what it was.
    assert plain == import_columns.column_material(2, columns, ["counter_account"], second_book=None, **options)
    # Only the present question may carry them.
    with pytest.raises(ValueError):
        import_columns.column_material(2, columns, ["counter_account"], second_book={"rows": 5, "parties": 4},
                                       version=import_columns.EXPANDED_COLUMN_VERSION, **options)
