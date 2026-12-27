"""A bare quotation mark inside a quoted cell keeps its row, and every other row of the table (F94).

An export that quotes every cell and does not double a mark inside one ("abc"de") was refused whole. All data is
synthetic; the expected cells and sums are written out by hand.
"""
import csv
import io
import json
import zipfile

import pytest

from app import feedback_import, import_originals, table_import, table_quotes, table_structure_reading
from test_automatic_table_import import preview
from test_table_structure_reading import committed, records


HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "币种", "余额", "摘要说明"]


def rows(count=20):
    """Payments of 1.00, 2.00 … in, from a balance of 1000.00."""
    balance, found = 1000, []
    for number in range(1, count + 1):
        balance += number
        found.append([f"2024-01-{number:02d} 09:00:00", "SYN-0001", "张三", f"SYN-1{number:03d}", "李四", "收",
                      f"{number}.00", "CNY", f"{balance}.00", f"转账{number}"])
    return found


def line(cells):
    return ",".join(f'"{cell}"' for cell in cells)


def text(*lines, end="\r\n"):
    return "".join(each + end for each in lines)


def table(*changed, count=20, end="\r\n"):
    """The heading and ``count`` rows, with the lines of ``changed`` ({row: line}) in place of their own."""
    lines = [line(cells) for cells in rows(count)]
    for number, written in dict(changed).items():
        lines[number - 1] = written
    return text(line(HEAD), *lines, end=end)


def noted(number, note):
    cells = rows()[number - 1]
    return number, line([*cells[:-1], note])


def cells_of(written):
    return list(csv.reader(io.StringIO(written, newline=""), strict=True))


# The text --------------------------------------------------------------

def test_a_sound_text_is_the_same_object():
    for sound in ("", "a,b\n1,2\n", table(), table(noted(3, 'abc""de')), table(noted(3, "first\r\nsecond")),
                  'a,"b"\r\n1,"2"\r\n', text(line(HEAD), *(line(cells[:-1]) for cells in rows(4)))):
        assert table_quotes.readable(sound) is sound


@pytest.mark.parametrize("note", ['abc"de', '"abc', 'abc"', '"', 'a"b"c', '"abc"', 'a""b"c'])
@pytest.mark.parametrize("column", [4, 9])
@pytest.mark.parametrize("end", ["\r\n", "\n", "\r"])
def test_the_mark_stays_in_its_cell_and_no_cell_moves(note, column, end):
    expected = [HEAD, *rows()]
    expected[7][column] = note
    read = table_quotes.readable(table((7, line(expected[7])), end=end))
    assert read.opened == {}
    assert cells_of(read) == expected
    # A text once read is sound.
    assert table_quotes.readable(str(read)) == read


@pytest.mark.parametrize("separator", [",", "\t", ";", "|"])
def test_every_separator_is_read_alike(separator):
    lines = [HEAD, *rows(4)]
    lines[2][-1] = 'abc"de'
    read = table_quotes.readable(text(*(separator.join(f'"{cell}"' for cell in cells) for cells in lines)))
    assert list(csv.reader(io.StringIO(read, newline=""), delimiter=separator, strict=True)) == lines


def test_a_cell_with_line_breaks_beside_a_bare_mark_reads_as_before():
    read = table_quotes.readable(table(noted(3, "first\r\nsecond\r\nthird"), noted(8, 'abc"de')))
    found = cells_of(read)
    assert len(found) == 21 and found[3][-1] == "first\r\nsecond\r\nthird" and found[8][-1] == 'abc"de'
    assert [each[:-1] for each in found[1:]] == [each[:-1] for each in rows()]


@pytest.mark.parametrize("written", [
    line(rows()[6][:-2]) + ',"abc"de"',          # one cell short
    line([*rows()[6][:-1], 'a"b', "again"]),      # one more
    line([*rows()[6][:-1], 'a","b"c']),           # a separator with its marks inside a cell
    line([*rows()[6][:4], 'a",', *rows()[6][5:]]),  # which of two overlapping separators is text cannot be told
    line([*rows()[6][:4], 'a",', *rows()[6][6:]]),  # the same, one cell short
])
def test_a_line_whose_cells_cannot_be_told_is_one_record_of_another_width(written):
    read = table_quotes.readable(table((7, written)))
    assert read.opened == {8: {"line": 8, "text": written, "cells": read.opened[8]["cells"]}}
    found = cells_of(read)
    assert len(found) == 21 and len(found[7]) != len(HEAD)
    assert found[:7] + found[8:] == [HEAD, *rows()[:6], *rows()[7:]]


def test_a_separator_beside_a_doubled_mark_is_not_given_to_either_cell():
    """1" beside ,"a: by the rules of CSV the separator would go to the first cell."""
    unclear = line([*rows()[6][:3], '1"', ',"a', *rows()[6][5:]])
    assert len(cells_of(unclear)[0]) == len(HEAD)
    assert table_quotes.readable(table((7, unclear))) == table((7, unclear))
    read = table_quotes.readable(table((7, unclear), noted(9, 'abc"de')))
    assert read.opened[8]["text"] == unclear and cells_of(read)[9][-1] == 'abc"de'


@pytest.mark.parametrize("changed", [
    [noted(7, 'abc"de\r\nmore')],                           # goes on in the next line
    [noted(7, 'he said "yes"\r\nand "no"')],
    # The rest of the cell looks like a record of its own.
    [(7, line([*rows()[6][:3], ""])[:-1] + "\r\n" + ",".join(["1"] * 9) + ',"a"')],
    [(7, line(rows()[6])[:-1] + '"x')],                    # does not end with a mark
    [(20, line(rows()[19])[:-4] + '"b')],                   # the file breaks off
    [(number, line(["a", 'b"c'])) for number in range(1, 9)],  # no table of this shape
])
def test_where_a_record_begins_is_not_guessed(changed):
    written = table(*changed)
    assert table_quotes.readable(written) is written


def test_a_heading_without_marks_changes_nothing():
    read = table_quotes.readable(text(",".join(HEAD), *(line(cells) for cells in rows(5)), line([*rows()[5][:-1], 'a"b'])))
    assert cells_of(read)[0] == HEAD and cells_of(read)[6][-1] == 'a"b'


@pytest.mark.parametrize("at", [2, 9])
def test_a_line_with_cells_without_quotes_is_no_line_of_one_cell(at):
    lines = [f'"2024-01-{day:02d} 09:00:00",-10.00,{10000 - 10 * day}.00,"房租{day}"' for day in range(1, 11)]
    lines[at] = lines[at][:-1] + '"x"'
    written = text('"交易时间","交易金额","余额","摘要说明"', *lines)
    assert table_quotes.readable(written) is written


def test_a_table_that_does_not_quote_every_cell_is_not_touched():
    plain = ",".join
    written = text(plain(HEAD), *(plain(cells) for cells in rows(5)), plain([*rows()[5][:-1], '"a"b"']))
    assert table_quotes.readable(written) is written


# The import --------------------------------------------------------------

def test_a_table_with_one_bare_mark_is_imported_whole(client, make_case):
    case = make_case()
    raw = table(noted(7, 'abc"de')).encode()
    view = preview(client, case, raw)
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (20, 0)
    _job, flows, stats = committed(client, case, view)
    assert stats["flows"] == 20 and stats["amount_totals"] == [{"currency": "CNY", "amount": "210.00"}]
    assert stats["import_coverage"]["unresolved_records"] == 0
    [marked] = [row for row in flows if row["amount"] == "7.00"]
    assert marked["summary"] == 'abc"de' and marked["payer_account"] == "SYN-1007"
    assert {row["amount"] for row in flows} == {f"{number}.00" for number in range(1, 21)}
    # The same table with the marks doubled gives the same payments.
    other = make_case("doubled")
    _job, doubled, _stats = committed(client, other, preview(client, other, table(noted(7, 'abc""de')).encode()))
    keep = ("amount", "payer_account", "payee_account", "summary", "trade_time", "balance", "currency")
    assert sorted([row[key] for key in keep] for row in flows) == sorted([row[key] for key in keep] for row in doubled)


@pytest.mark.parametrize("number", [1, 7, 20])
@pytest.mark.parametrize("written", [
    lambda cells: line(cells[:-2]) + ',"abc"de"', lambda cells: line([*cells[:-1], 'a","b"c']),
    lambda cells: line([*cells[:4], 'a",', *cells[6:]])])
def test_a_line_that_cannot_be_read_waits_alone(client, make_case, number, written):
    case, bad = make_case(), written(rows()[number - 1])
    view = preview(client, case, table((number, bad)).encode())
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (19, 1)
    _job, flows, stats = committed(client, case, view)
    assert stats["flows"] == 19 and stats["amount_totals"] == [{"currency": "CNY", "amount": f"{210 - number}.00"}]
    assert stats["import_coverage"]["unresolved_records"] == 1
    [waiting] = [record for record in records(client, case, view) if record["disposition"] == "unresolved"]
    assert (waiting["source_row"], waiting["reason_code"]) == (number + 1, "row_width")
    note = json.loads(waiting["details"][table_structure_reading.DETAIL_FIELD])["misaligned_row"]
    assert note == {"line": number + 1, "text": bad}
    assert f"文件第 {number + 1} 行" in waiting["details"]["reason"]


def feedback(count=20, marked=None, bad=None):
    """A bank feedback table of 28 columns; the note of row ``marked`` holds a mark, row ``bad`` has lost its columns."""
    lines = [line(feedback_import.COLUMNS)]
    balance = 1000
    for number in range(1, count + 1):
        balance += number
        values = dict.fromkeys(feedback_import.COLUMNS, "")
        values.update({"交易卡号": "6222000000000001", "交易账号": "1000000000000001", "交易方户名": "张三",
                       "交易时间": f"202401{number:02d}090000", "交易金额": f"{number}.00", "交易余额": f"{balance}.00",
                       "收付标志": "进", "交易对手账卡号": f"62220000000010{number:02d}", "对手户名": "李四",
                       "交易币种": "CNY", "交易是否成功": "01", "摘要说明": 'abc"de' if number == marked else "转账"})
        cells = [values[name] for name in feedback_import.COLUMNS]
        lines.append(line(cells[:20]) + ',"a"b"' if number == bad else line(cells))
    return text(*lines).encode()


def archive(payload):
    held = io.BytesIO()
    with zipfile.ZipFile(held, "w") as target:
        target.writestr("交易明细信息.csv", payload)
    return held.getvalue()


@pytest.mark.parametrize("carrier", ["table.csv", "table.zip"])
@pytest.mark.parametrize("bad", [None, 9, 20])
def test_a_feedback_table_keeps_its_other_rows(client, make_case, carrier, bad):
    case = make_case()
    raw = feedback(marked=5, bad=bad)
    view = preview(client, case, archive(raw) if carrier.endswith("zip") else raw, carrier)
    _job, flows, stats = committed(client, case, view)
    total = 210 - (bad or 0)
    assert stats["flows"] == 20 - bool(bad) and stats["amount_totals"] == [{"currency": "CNY", "amount": f"{total}.00"}]
    assert [row["summary"] for row in flows if row["amount"] == "5.00"] == ['abc"de']
    assert stats["import_coverage"]["unresolved_records"] == bool(bad)


HALVES = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "借方金额", "贷方金额", "余额", "币种", "摘要"]


def paid(first, last, *more):
    """Payments out of ``first``.00 to ``last``.00."""
    balance, found = 10000 - sum(range(first)), []
    for number in range(first, last + 1):
        balance -= number
        found.append([f"2024-01-{number:02d} 09:00:00", "SYN-0001", "张三", f"SYN-1{number:03d}", "李四",
                      f"{number}.00", "", f"{balance}.00", "CNY", f"转账{number}", *more])
    return found


def without_its_balance(cells):
    """The line lost a cell; its party's name ends with a mark and a comma, so that it seems to have them all."""
    return line([*cells[:4], '李",', *cells[5:7], *cells[8:]])


@pytest.mark.parametrize("lines, number, total", [
    # Lines of two cells outnumber the payments.
    ([line([f"项目{n}", f"值{n}"]) for n in range(9)] + [line(HALVES)]
     + [without_its_balance(cells) if n == 3 else line(cells) for n, cells in enumerate(paid(1, 6))], 14, "17.00"),
    # A second table with a column more.
    ([line(HALVES), *map(line, paid(1, 12)), line([*HALVES, "渠道"])]
     + [without_its_balance(cells) if n == 2 else line(cells) for n, cells in enumerate(paid(13, 18, "网银"))], 17, "156.00"),
])
def test_an_open_line_is_never_counted_whatever_width_it_seems_to_have(client, make_case, lines, number, total):
    case = make_case()
    view = preview(client, case, text(*lines).encode())
    _job, flows, stats = committed(client, case, view)
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": total}]
    assert {row["payer_account"] for row in flows} == {"SYN-0001"}
    [waiting] = [record for record in records(client, case, view) if record["disposition"] == "unresolved"]
    assert (waiting["source_row"], waiting["reason_code"]) == (number, "row_width")


def test_a_marked_line_of_a_second_table_is_read_by_its_own_heading():
    second = paid(13, 18, "网银")
    second[2][4] = '李"四'
    read = table_quotes.readable(text(line(HALVES), *map(line, paid(1, 12)), line([*HALVES, "渠道"]), *map(line, second)))
    assert read.opened == {} and cells_of(read)[-6:] == second


def test_an_open_line_is_no_total(client, make_case):
    case, bad = make_case(), line([*rows()[6][:-2], '合计"x"'])
    view = preview(client, case, table((7, bad)).encode())
    _job, _flows, stats = committed(client, case, view)
    assert stats["amount_totals"] == [{"currency": "CNY", "amount": "203.00"}]
    [waiting] = [record for record in records(client, case, view) if record["disposition"] != "imported"
                 and record["reason_code"] != "transaction_valid"]
    assert (waiting["source_row"], waiting["disposition"], waiting["reason_code"]) == (8, "unresolved", "row_width")


@pytest.mark.parametrize("bad", [
    line(HEAD[:-1]).replace("余额", '余"额'), '"账号：","SYN-0002"x","户名：","李四"', '"币种：","美元"x"',
    '"账号：","SYN-0002","起始日期","2024-01-08","户名","李"四"', '"账号：SYN-0002","查询日期：","2024-01-08","a"b"',
    '"单位：万元","打印日期","2024-01-08","x"y"', '"以下金额均为万元","x"y"',
    '"客户姓名：","李四","客户号","SYN-0002","x"y"', '"6222000000000999","李四","x"y"',
    '"2024-01-08","账号：SYN-0002","x"y"', '"","","","","","","","","a"b"', '"合计","单位：万元","x"y"',
    '"合计","105.00","x"y","单位：万元"',
    '"合计","","","","","","7.00","CNY","a"b"', '"小计","105.00","李"四","账号：SYN-0002"', '"小计","账号：SYN-0002 "x""'])
def test_a_line_that_may_speak_of_the_rows_below_it_is_not_passed_over(bad):
    raw = table((7, bad)).encode()
    with pytest.raises(table_import.TableImportError, match="CSV引号或记录结构损坏"):
        table_import.parse(io.BytesIO(raw), suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                           _structure_reading=True)


@pytest.mark.parametrize("note", ["备注：本行{}的说明", "账号：SYN-0002 户名：{}"])
def test_a_line_of_one_cell_reads_as_without_its_marks(note):
    found = []
    for name in ('"李四"', "李四"):
        plan = table_import.parse(io.BytesIO(table((7, line([note.format(name)]))).encode()), suffix=".csv",
                                  profile=table_import.VOUCHER_REFERENCE_PROFILE, _structure_reading=True)
        found.append([(row["source_row"], row["disposition"], row["reason_code"]) for row in plan["records"]])
    assert found[0] == found[1] and len(found[0]) == 20


def pages(third):
    """A statement of two pages: its account stands above the first heading alone."""
    head = ["交易时间", "对方账号", "对方户名", "借方金额", "贷方金额", "余额", "摘要说明"]
    entries = [line([cells[0], *cells[3:8], cells[9]]) for cells in paid(1, 14)]
    entries[2] = third([paid(3, 3)[0][n] for n in (0, 3, 4, 5, 6, 7, 9)])
    return text(line(["账号：SYN-0001 户名：张三"]), line(head), *entries[:7], line(head), *entries[7:]).encode()


@pytest.mark.parametrize("third", [
    lambda cells: line([*cells[:5], 'a"b']), lambda cells: line([*cells[:-1], 'a","b"c'])])
def test_an_open_line_does_not_end_the_statement_of_the_next_page(client, make_case, third):
    case = make_case()
    _job, _flows, stats = committed(client, case, preview(client, case, pages(third)))
    assert stats["flows"] == 13 and stats["amount_totals"] == [{"currency": "CNY", "amount": "102.00"}]


def test_long_cells_are_read_whatever_limit_the_csv_module_has():
    former = csv.field_size_limit()
    long, longest = "长" * 200_000, "长" * (table_quotes._LONGEST_CELL + 1)
    try:
        csv.field_size_limit(131072)
        read = table_quotes.readable(table(noted(3, long), noted(7, 'abc"de')))
        assert cells_of(read)[3][-1] == long and cells_of(read)[7][-1] == 'abc"de'
        written = table(noted(3, longest), noted(7, 'abc"de'))
        csv.field_size_limit(131072)
        assert table_quotes.readable(written) is written
    finally:
        csv.field_size_limit(former)


def test_a_cell_written_as_a_formula_leaves_the_text_as_it_is():
    """="00124" opens with no mark: the strict reader takes it, and so did every reader that uses only that."""
    written = table((7, line(rows()[6]).replace('"SYN-1007"', '="00124"')))
    assert cells_of(written)[7][3] == '="00124"'
    assert table_quotes.readable(written) is written


def test_the_confirmed_columns_keep_an_open_line_apart():
    raw = text(line(HALVES), *(without_its_balance(cells) if n == 3 else line(cells)
                               for n, cells in enumerate(paid(1, 6)))).encode()
    sheet = table_import._confirmed_csv_sheet(raw, {"encoding": "utf-8-sig", "sha256": ""})
    assert list(sheet["open_lines"]) == [5] and len(sheet["rows"][4]) != len(HALVES)


# Its originals and earlier readings --------------------------------------

def test_the_original_row_shows_the_cells_that_were_read():
    raw = table(noted(3, "first\r\nsecond"), noted(7, 'abc"de'), (9, line(rows()[8][:5]) + ',"a"b"'))
    document = {"header_row": 1, "columns": table_import._columns(HEAD, table_import.VOUCHER_REFERENCE_PROFILE)}
    with import_originals.csv_original_records(io.BytesIO(raw.encode()), "utf-8-sig", document,
                                              table_import.VOUCHER_REFERENCE_PROFILE) as found:
        found = list(found)
    assert found == cells_of(table_quotes.readable(raw))
    assert found[7][-1] == 'abc"de' and found[20] == rows()[19]


def test_the_original_view_agrees_with_the_import_and_reads_a_long_table(monkeypatch):
    # A record by the rules of CSV before the first line that is none, and a mark far behind the limit of one record.
    unclear = line([*rows()[6][:3], '1"', ',"a', *rows()[6][5:]])
    raw = table((7, unclear), noted(19, 'abc"de'))
    monkeypatch.setattr(import_originals, "MAX_PAGE_BYTES", 400)
    assert len(raw) > 1000
    found = list(import_originals._csv_records(io.StringIO(raw, newline=""), ","))
    assert found == cells_of(table_quotes.readable(raw)) and len(found) == 21 and found[19][-1] == 'abc"de'


def test_an_earlier_reading_refuses_the_table_as_it_did():
    raw = table(noted(7, 'abc"de')).encode()
    with table_structure_reading.reading(22), pytest.raises(table_import.TableImportError, match="CSV引号或记录结构损坏"):
        table_import._csv(raw, ".csv", table_import.VOUCHER_REFERENCE_PROFILE)
    with table_structure_reading.reading(True):
        [sheet] = table_import._csv(raw, ".csv", table_import.VOUCHER_REFERENCE_PROFILE)
    assert len(sheet["rows"]) == 21


def test_the_rust_staging_gives_the_same_rows(client, make_case, monkeypatch):
    from app import import_staging
    if import_staging._native is None:
        pytest.skip("run scripts/build_native.py first")
    raw, found = table(noted(7, 'a"b"c'), noted(8, '"'), (9, line(rows()[8][:7]) + ',"a"b"')).encode(), []
    for module in (import_staging._native, None):
        monkeypatch.setattr(import_staging, "_native", module)
        case = make_case(f"Rust {module is not None}")
        view = preview(client, case, raw)
        _job, flows, stats = committed(client, case, view)
        assert stats["flows"] == 19
        found.append(([{key: record[key] for key in ("source_row", "disposition", "reason_code", "details")}
                       for record in records(client, case, view)],
                      sorted((row["amount"], row["summary"], row["payer_account"], row["balance"]) for row in flows)))
    assert found[0] == found[1]
