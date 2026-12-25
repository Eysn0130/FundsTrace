"""A question about a flag shows every value of it with the amounts and balances around it. Synthetic originals only."""
from app.services.decisions import import_columns, import_queue, shown_text
from app.services.decisions.import_columns import Column
from app.services.decisions.import_options import Column as Survey
from test_automatic_table_import import preview


def _places(cells):
    column = Survey(("direction",))
    for row, value in enumerate(cells, 2):
        column.add(row, value)
    return column.places


def _ask(columns, rows, fields=("direction",), column=1, **options):
    return import_columns.column_material(column, columns, fields, header_row=1, sample_rows=rows, **options)


def test_each_value_brings_the_postings_on_both_sides_of_its_first_two_places():
    assert _places(["来", "来", "来", "", "来", "去", "来", "去"]) == [[[2, 3], [2, 3, 4]], [[6, 7, 8], [8, 9]]]
    assert import_columns.flag_rows([2, 3, 4], _places(["来"] * 5 + ["去", "来"])) == [2, 3, 4, 6, 7, 8]
    # Long text and values past the fourth are no flag to show; the rows stay within the limit.
    assert _places(["说明" * 7, "来"]) == [[[2, 3]]]
    many = _places([f"V{n}" for n in range(9) for _ in range(4)])
    assert len(many) == import_columns.FLAG_VALUES
    rows = import_columns.flag_rows([2, 3, 4], many)
    assert rows == sorted(set(rows)) and {2, 3, 4} < set(rows) and len(rows) <= import_columns.FLAG_ROWS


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
    balance, lines = 1000, ["交易时间,交易金额,进出,账号,附言,余额"]
    for n, flag in enumerate(flags):
        amount = 10 + n
        balance += amount if flag == "1" else -amount
        lines.append(f"2026-01-{n + 1:02d} 10:00:00,{amount}.00,{flag},SYN-A,普通附言{n},{balance}.00")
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
    assert all(scope["sample_rows"] == [2, 3, 4] for _p, key, _c, scope, _h in asks if key[2] != "C3")
