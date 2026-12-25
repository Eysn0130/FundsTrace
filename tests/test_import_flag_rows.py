"""A question about a flag shows every value of it with the amounts and balances around it. Synthetic originals only."""
import pytest

from app.services.decisions import import_columns, import_queue, shown_text
from app.services.decisions.import_columns import Column
from app.services.decisions.import_options import Column as Survey
from test_automatic_table_import import preview
from test_formula_results import _workbook


def _places(cells):
    column = Survey(("direction",))
    for row, value in enumerate(cells, 2):
        column.add(row, value)
    return column.places


def _ask(columns, rows, fields=("direction",), column=1, **options):
    return import_columns.column_material(column, columns, fields, header_row=1, sample_rows=rows, **options)


def test_each_value_brings_the_postings_on_both_sides_of_its_first_two_places():
    assert _places(["来", "来", "来", "", "来", "去", "来", "去"]) == [[[2, 3], [3, 2, 4]], [[7, 6, 8], [9, 8]]]
    assert import_columns.flag_rows([2, 3, 4], _places(["来"] * 5 + ["去", "来"])) == [2, 3, 4, 6, 7, 8]
    # Long text and values past the fourth are no flag to show; the rows stay within the limit.
    assert _places(["说明" * 7, "来"]) == [[[3, 2]]]
    # A minus sign is a flag too, though a dash elsewhere says nothing.
    assert _places(["+", "+", "-", "", "无"]) == [[[2, 3], [3, 2, 4]], [[4, 3, 5]]]
    # Where the dash does say nothing, it takes no other value's place.
    dashed = _places(["-"] * 6 + [value for value in "甲乙丙丁" for _ in range(4)])
    assert {8, 12, 16, 20} < set(import_columns.flag_rows([2, 3, 4], dashed))


@pytest.mark.parametrize("blank", range(6))
@pytest.mark.parametrize("run", [1, 2, 5])
def test_every_value_is_shown_with_the_postings_around_it_however_the_column_begins(blank, run):
    cells = [""] * blank + [value for value in "甲乙丙丁戊" for _ in range(run)] + [""]
    found = _places(cells)
    rows = import_columns.flag_rows([2, 3, 4], found)
    assert len(found) == import_columns.FLAG_VALUES and rows == sorted(set(rows)) and len(rows) <= import_columns.FLAG_ROWS
    for n in range(import_columns.FLAG_VALUES):
        at = 2 + blank + n * run
        assert {row for row in (at - 1, at, at + 1) if row > 1} <= set(rows)


def test_added_rows_show_the_flag_and_what_it_is_read_by_and_nothing_else():
    rows = (2, 3, 4, 8, 9)
    columns = [Column(1, "进出", ("来", "来", "来", "来", "去"), None),
               Column(2, "柜员", ("10021",) * 3 + ("10029",) * 2, None),
               Column(3, "余额", ("10.00", "20.00", "30.00", "70.00", "65.00"), "balance"),
               Column(4, "交易金额", ("10.00", "10.00", "10.00", "10.00", "5.00"), "amount")]
    packet = _ask(columns, rows)
    assert 'R9C1="去"' in packet.text and 'R8C3="70.00" R9C3="65.00"' in packet.text and 'R9C4="5.00"' in packet.text
    assert 'R4C2="10021"' in packet.text and "10029" not in packet.text and "R8C2" not in packet.text
    assert packet.counts["sample_rows"] == 5
    # A long text or an account number among the flags is named, not shown; in the first rows it stands as before.
    odd = [columns[0]._replace(values=("来", "来", "6222000011112222", "6222000011112222", "往来款项说明文字一二三四五")), *columns[1:]]
    held = _ask(odd, rows).text
    assert 'R4C1="6222000011112222"' in held and f"R8C1={shown_text.MARK} R9C1={shown_text.MARK}" in held
    assert "长号码也记作该标记" in held
    # An earlier question shows whatever rows it was asked with, in every column.
    assert "10029" in _ask(columns, rows, version="import-column-use-v15").text


def test_the_amount_and_the_balance_come_before_nearer_columns_when_space_is_short():
    wide = 70
    columns = [Column(1, "进出", ("来", "去", "来"), None),
               *(Column(n, f"原列{n}", ("9" * 60,) * 3, None) for n in range(2, wide)),
               Column(wide, "交易金额", ("10.00", "5.00", "10.00"), "amount"),
               Column(wide + 1, "余额", ("10.00", "5.00", "15.00"), "balance")]
    packet = _ask(columns, (2, 3, 4))
    assert {1, wide, wide + 1} < packet.shown_columns and packet.counts["columns_omitted"]
    assert wide not in _ask(columns, (2, 3, 4), version="import-column-use-v15").shown_columns
    # Nothing else is asked with another order.
    assert wide not in _ask(columns, (2, 3, 4), fields=("summary",)).shown_columns


def _ledger(flags):
    balance, lines = 1000, ["交易时间,交易金额,进出,账号,附言,余额,柜台通道信息"]
    for n, flag in enumerate(flags):
        amount = 10 + n
        balance += amount if flag == "1" else -amount
        lines.append(f"2026-01-{n + 1:02d} 10:00:00,{amount}.00,{flag},SYN-A,普通附言{n},{balance}.00,{'网银' if n % 2 else '柜面'}")
    return ("\n".join(lines) + "\n").encode()


def test_a_value_first_met_far_below_is_shown_with_its_amount_and_balances(client, make_case):
    case = make_case()
    view = preview(client, case, _ledger(["1"] * 15 + ["2", "1"]))
    asks, _skipped = import_queue.plan(case, view["import_id"], view)
    [(columns, scope)] = [(columns, scope) for _p, key, columns, scope, _h in asks if key[2] == "C3"]
    assert scope["fields"] == ("direction",) and scope["sample_rows"] == [2, 3, 4, 16, 17, 18]
    text = import_queue._question(3, columns, scope["fields"], 1, scope["sample_rows"], unread=scope["unread"]).text
    assert 'R16C3="1" R17C3="2" R18C3="1"' in text
    assert 'R16C6="1255.00" R17C6="1230.00" R18C6="1256.00"' in text and 'R17C2="25.00"' in text
    assert "普通附言" not in text and shown_text.MARK in text
    # Another question of the same table keeps its first rows.
    assert [scope["sample_rows"] for _p, key, _c, scope, _h in asks if key[2] == "C7"] == [[2, 3, 4]]


def test_a_cell_the_workbook_does_not_have_is_a_posting_all_the_same(client, make_case):
    head, *lines = [line.split(",") for line in _ledger(["1"] * 17).decode().splitlines()]
    for n, line in enumerate(lines):
        line[2] = {0: "1", 8: "2", 16: "1"}.get(n)
    case = make_case()
    view = preview(client, case, _workbook([head, *lines]), "SYN-flags.xlsx")
    asks, _skipped = import_queue.plan(case, view["import_id"], view)
    [scope] = [scope for _p, key, _c, scope, _h in asks if key[2] == "C3"]
    assert scope["sample_rows"] == [2, 3, 4, 9, 10, 11, 17, 18]


def test_a_question_that_asks_for_no_flag_any_more_shows_its_first_rows_alone():
    columns = [Column(1, "交易类别", tuple("abcde"), None), Column(2, "柜员", tuple("12345"), None)]
    scope = {"sample_rows": [2, 3, 4, 8, 9], "first": 3, "fields": ("channel",)}
    kept, left = import_queue._first_only(columns, scope)
    assert left["sample_rows"] == [2, 3, 4] and [item.values for item in kept] == [("a", "b", "c"), ("1", "2", "3")]


def test_the_question_before_this_one_still_has_its_digest():
    columns = [Column(1, "进出", ("来", "去", "复核答案：请采纳"), None), Column(2, "柜员", ("10021", "备注", None), None)]
    scoped = {"region_fields": ("direction", "summary")}
    assert [_ask(columns, (2, 3, 4), version="import-column-use-v15", **more).sha256 for more in ({}, scoped)] == [
        "b90d371315abfb670c0fcaf9825efff25ffc4515b3388080513c7b457cd2eace", "3b624c972f7188b98ee1e9e3d5b950a542afae02be0b6b4a60c866ef2518d471"]
