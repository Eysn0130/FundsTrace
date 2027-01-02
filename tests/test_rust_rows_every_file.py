"""Rows of every file type go to the Rust field reader, and each says what the full Python reading says.

The counts are part of the test: a change that quietly sends ordinary rows back to Python fails here.
"""
import csv
import datetime as dt
import io
import json
import os
import time
import zipfile

import openpyxl
import pytest

from app import diagnostics, native, row_readers, statement_field_plan, table_archive, table_import as table

pytestmark = pytest.mark.skipif(native.module is None, reason="build the enabled module with scripts/build_native.py")

HEADERS = ["交易流水号", "交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "对方开户行", "收支标志", "交易金额",
           "交易后余额", "币种", "摘要", "交易渠道"]
TIME, OTHER, AMOUNT, BALANCE = 1, 4, 8, 9
ROWS = 80  # More than the 64 rows from which a table is read in windows.


def ledger():
    """(typed, text) rows of one book whose balances add up."""
    balance, typed = 50000, []
    for i in range(ROWS):
        amount, out = 100 + i * 7 % 50 + (i % 4) * .25, i % 3
        balance += -amount if out else amount
        typed.append([f"SYN{i:06d}", dt.datetime(2031, 3, 1 + i // 20, 9, i % 60, 7), "6222000000000011", "合成甲",
                      f"62220000000{i % 9 + 1:05d}", "合成乙", "合成银行", "支出" if out else "收入", amount, balance, "CNY",
                      "货款", "网银"])
    return typed


def text(rows):
    return [[cell.isoformat(sep=" ") if isinstance(cell, dt.datetime) else f"{cell:.2f}" if type(cell) in (int, float)
             else cell for cell in row] for row in rows]


def delimited(rows, separator=",", encoding="utf-8-sig", above="", headers=HEADERS):
    out = io.StringIO()
    csv.writer(out, delimiter=separator, lineterminator="\r\n").writerows([headers, *rows])
    return (above + out.getvalue()).encode(encoding)


def workbook(rows, change=lambda sheet: None):
    book = openpyxl.Workbook()
    sheet = book.active
    for row in [HEADERS, *rows]:
        sheet.append(row)
    change(sheet)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def old_workbook(rows, change=lambda sheet, style: None):
    xlwt = pytest.importorskip("xlwt")
    book = xlwt.Workbook(encoding="gbk")
    sheet, clock = book.add_sheet("流水"), xlwt.easyxf(num_format_str="yyyy-mm-dd hh:mm:ss")
    for number, row in enumerate([HEADERS, *rows]):
        for column, cell in enumerate(row):
            sheet.write(number, column, cell, *([clock] if isinstance(cell, dt.datetime) else []))
    change(sheet, lambda shown: xlwt.easyxf(num_format_str=shown))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def packed(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return out.getvalue()


@pytest.fixture
def seen(monkeypatch):
    """What the import read: rows per table, rows the Rust reader answered, and answers unlike the full Python reading."""
    monkeypatch.setenv("FUNDS_TRACE_READERS", "0")
    found = {"rows": {}, "rust": {}, "python": set(), "unlike": []}
    call, full, inside = statement_field_plan._Window.__call__, table._interpret_table_row, []

    def count(kind):
        place = os.path.basename(table._MEMBER_SCOPE.get() or "")
        found[kind][place] = found[kind].get(place, 0) + 1

    def offered(window, row, *args, **options):
        inside.append(True)
        try:
            answer = call(window, row, *args, **options)
        finally:
            inside.pop()
        count("rows")
        if window.accepted is not None:
            count("rust")
            other = full(row, *args, **options)
            if repr((answer[:3], answer[4])) != repr((other[:3], other[4])) or answer[3] is not other[3]:
                found["unlike"].append(options["source_row"])
        else:
            found["python"].add(options["source_row"])
        return answer

    def whole(*args, **options):
        if not inside:
            count("rows")
        return full(*args, **options)

    monkeypatch.setattr(statement_field_plan._Window, "__call__", offered)
    monkeypatch.setattr(table, "_interpret_table_row", whole)
    return found


def upload(client, case, name, content):
    answer = client.post("/api/import/preview", params={"case_id": case}, files={"file": (name, content)})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_an_old_workbook_in_an_archive_leaves_every_table_on_the_fast_reader(client, make_case, seen):
    """One .xls gives the whole archive another profile, which once sent the rows of every table to Python."""
    typed = ledger()
    plain = text(typed)
    kinds = {"a.csv": delimited(plain), "b.csv": delimited(plain, encoding="gb18030"), "c.tsv": delimited(plain, "\t"),
             "d.txt": delimited(plain), "e.csv": delimited(plain, above="合成银行交易明细\r\n"), "f.xlsx": workbook(plain),
             "g.xlsx": workbook(typed), "h.xls": old_workbook(plain), "i.xls": old_workbook(typed)}
    case = make_case()
    preview = upload(client, case, "混合.zip", packed(kinds))
    assert not seen["unlike"]
    assert sum(seen["rows"].values()) >= ROWS * len(kinds)
    assert seen["rust"] == seen["rows"]
    client.post("/api/import/commit", json={"case_id": case, "import_id": preview["import_id"], "mode": preview["mode"],
                                            "mapping": preview["mapping"], "mark_accounts": ""}).raise_for_status()
    for _ in range(600):
        now = client.get("/api/import/progress", params={"case_id": case, "import_id": preview["import_id"]}).json()
        if now["stage"] in ("done", "error"):
            break
        time.sleep(.1)
    assert now["stage"] == "done"


@pytest.mark.parametrize("name", ("one.csv", "one.tsv", "one.xlsx", "one.xls"))
def test_a_file_alone_is_on_the_fast_reader(client, make_case, seen, name):
    typed = ledger()
    content = {"csv": lambda: delimited(text(typed)), "tsv": lambda: delimited(text(typed), "\t"),
               "xlsx": lambda: workbook(typed), "xls": lambda: old_workbook(typed)}[name.split(".")[1]]()
    upload(client, make_case(), name, content)
    assert not seen["unlike"]
    assert sum(seen["rust"].values()) == sum(seen["rows"].values()) >= ROWS


def test_amounts_with_thousands_commas_are_on_the_fast_reader(client, make_case, seen):
    rows = text(ledger())
    for row in rows:
        row[AMOUNT], row[BALANCE] = (f"{float(row[place]) * 30:,.2f}" for place in (AMOUNT, BALANCE))
    assert "," in rows[0][AMOUNT]
    upload(client, make_case(), "one.csv", delimited(rows))
    assert not seen["unlike"]
    assert sum(seen["rust"].values()) == sum(seen["rows"].values()) >= ROWS


def rows_read():
    """The counts each preview left in the diagnostics, by its import."""
    found = [json.loads(line) for line in diagnostics.path().read_text().splitlines()] if diagnostics.path().exists() else []
    return {entry["import_id"]: dict((code, int(number)) for code, _, number in (part.partition(":") for part in entry["rows_read"].split(",")))
            for entry in found if entry["event"] == "import_rows_read"}


@pytest.mark.parametrize("readers", ("0", "2"))
def test_the_diagnostics_say_how_many_rows_went_to_each_reader_and_why(client, make_case, monkeypatch, readers):
    """Nothing else tells that a change sends ordinary rows back to Python: the results are the same."""
    monkeypatch.setenv("FUNDS_TRACE_READERS", readers)
    case, ordinary, refund = make_case(), text(ledger()), text(ledger())
    refund[7][11] = "退款手续费冲正"
    no_account = delimited([row[:2] + row[3:] for row in ordinary], headers=HEADERS[:2] + HEADERS[3:])
    preview = upload(client, case, "三.zip", packed({
        "a.csv": delimited(ordinary), "b.csv": no_account, "c.csv": delimited(ordinary[:20])}))
    assert rows_read()[preview["import_id"]] == {row_readers.RUST: ROWS, "no_self_account": ROWS, "few_rows": 20}
    # A reversal is left to the full reader, and the table is read once more for it.
    preview = upload(client, case, "one.csv", delimited(refund))
    counts = rows_read()[preview["import_id"]]
    assert counts.pop(row_readers.RUST) >= ROWS - 1 and set(counts) <= {"settings", "remark"} and sum(counts.values()) in (1, 2)


def test_an_ordinary_table_is_read_by_rust_alone(client, make_case):
    preview = upload(client, make_case(), "one.xlsx", workbook(ledger()))
    assert rows_read()[preview["import_id"]] == {row_readers.RUST: ROWS}


def test_typed_cells_do_not_hide_why_a_table_is_left_to_python(client, make_case):
    def unclaimed(sheet):
        sheet.cell(1, OTHER + 1, "没有用途的列")
    preview = upload(client, make_case(), "one.xlsx", workbook(ledger(), unclaimed))
    assert rows_read()[preview["import_id"]] == {"no_counter_account": ROWS}


def test_a_second_preview_leaves_its_counts_too(client, make_case):
    case = make_case()
    preview = upload(client, case, "one.csv", delimited(text(ledger())))
    lines = len(diagnostics.path().read_text().splitlines())
    again = client.post("/api/import/repreview", json={"case_id": case, "import_id": preview["import_id"], "mode": preview["mode"], "mapping": preview["mapping"]})
    assert again.status_code == 200, again.text
    assert len(diagnostics.path().read_text().splitlines()) == lines + 1


def test_without_the_fast_reader_the_diagnostics_say_so(client, make_case, monkeypatch):
    monkeypatch.setenv("FUNDS_TRACE_STATEMENT_FIELDS", "0")
    preview = upload(client, make_case(), "one.csv", delimited(text(ledger())))
    assert rows_read()[preview["import_id"]] == {"off": ROWS}


def without(rows, *columns):
    """The rows and headings of a table that does not have these columns."""
    left = [index for index, heading in enumerate(HEADERS) if heading not in columns]
    return [[row[index] for index in left] for row in rows], [HEADERS[index] for index in left]


@pytest.mark.parametrize("above", ("", "合成银行交易明细\r\n", "币种：人民币\r\n", "币种：美元\r\n", "单位：万元\r\n"))
def test_a_table_without_a_currency_column_is_on_the_fast_reader(client, make_case, seen, monkeypatch, above):
    """It counts as yuan, unless the sheet names another currency: that is held against the row after either reader."""
    rows, headers = without(text(ledger()), "币种")
    content = delimited(rows, headers=headers, above=above)
    preview = upload(client, make_case(), "one.csv", content)
    assert not seen["unlike"] and sum(seen["rows"].values()) >= ROWS
    if "万元" not in above:  # A unit of its own is read by Python.
        assert seen["rust"] == seen["rows"]
    assert read(content, ".csv", 1, monkeypatch) == read(content, ".csv", 0, monkeypatch)
    assert preview["import_id"]


def read(content, suffix, on, monkeypatch):
    monkeypatch.setenv("FUNDS_TRACE_STATEMENT_FIELDS", str(on))
    profile = table.VOUCHER_REFERENCE_XLS_PROFILE if suffix == ".xls" else table.VOUCHER_REFERENCE_PROFILE
    plan = table.parse(io.BytesIO(content), suffix=suffix, profile=profile, _structure_reading=True, _amount_sign=True)
    return ([(record["source_row"], record["disposition"], record["reason_code"], repr(dict(record["details"])))
             for record in plan["records"]], repr(plan["rows"]), repr(plan["stats"]))


# line of the sheet -> what its cell brings that a text does not; each is left to the full reader.
CARE = {
    5: (TIME, dt.datetime(2031, 3, 1), "yyyy-mm-dd hh:mm:ss"),  # a clock at midnight may be a day alone
    9: (AMOUNT, 103.004, "0.00"),  # shown as a cent, held as less
    11: (AMOUNT, 120, '0!.0,"万"'),  # shown as another number
    13: (OTHER, 6222000000000012, "0"),  # an account held as a number
    15: (OTHER, 6222000000000012345, "0"),  # more digits than Excel keeps
    17: (AMOUNT, True, "General"),
}


@pytest.mark.parametrize("suffix", (".xlsx", ".xls"))
def test_cells_that_say_more_than_their_text_are_left_to_the_full_reader(seen, monkeypatch, suffix):
    def newer(sheet):
        for number, (column, value, shown) in CARE.items():
            cell = sheet.cell(number, column + 1, value)
            cell.number_format = shown
        sheet.cell(19, AMOUNT + 1, "=100+1")  # a formula without a stored result
        sheet.cell(21, AMOUNT + 1, "#N/A").data_type = "e"
        sheet.cell(7, TIME + 1).number_format = "yyyy-mm-dd"  # shows the day alone; the clock it holds is read all the same
        # Merged and hidden cells are read by the sheet, before its rows: the reader sees what the full one sees (31: no account).
        sheet.merge_cells(start_row=30, end_row=31, start_column=OTHER + 1, end_column=OTHER + 1)
        sheet.row_dimensions[33].hidden = True
        sheet.column_dimensions["D"].hidden = True

    def older(sheet, style):
        xlwt = pytest.importorskip("xlwt")
        sheet._cell_overwrite_ok = True
        for number, (column, value, shown) in CARE.items():
            sheet.write(number - 1, column, value, style(shown))
        sheet.write(18, AMOUNT, xlwt.Formula("100+1"))
        sheet.write(20, AMOUNT, xlwt.Formula("1/0"))

    content = workbook(ledger(), newer) if suffix == ".xlsx" else old_workbook(ledger(), older)
    after = read(content, suffix, 1, monkeypatch)
    assert not seen["unlike"]
    assert seen["python"] == {*CARE, 19, 21, *([31] if suffix == ".xlsx" else [])} and seen["rust"]
    assert after == read(content, suffix, 0, monkeypatch)


def told(value):
    """Everything a plan holds, with its packed notes opened."""
    if hasattr(value, "items"):
        return {repr(key): told(item) for key, item in value.items() if key != "_details_pool"}
    return [type(value).__name__, *map(told, value)] if isinstance(value, (list, tuple)) else repr(value)


@pytest.mark.parametrize("suffix", (".csv", ".tsv", ".xlsx", ".xls"))
def test_the_whole_plan_is_the_same_without_the_fast_reader(monkeypatch, suffix):
    """Nothing watches the rows here: a count beside them could do what the fast reader left undone."""
    typed = ledger()
    content = {".csv": lambda: delimited(text(typed)), ".tsv": lambda: delimited(text(typed), "\t"),
               ".xlsx": lambda: workbook(typed), ".xls": lambda: old_workbook(typed)}[suffix]()
    plans = []
    for on in "1", "0":
        monkeypatch.setenv("FUNDS_TRACE_STATEMENT_FIELDS", on)
        archive = io.BytesIO(packed({"a" + suffix: content}))
        plans.append(told(table_archive.parse(
            archive, structure_reading=True, amount_sign=True, profile=table_archive.evidence_profile(archive),
            member_isolation=table_archive.MEMBER_ISOLATION_POLICY, member_retention=table_archive.MEMBER_RETENTION_POLICY)))
    assert plans[0] == plans[1] and plans[0]["'rows'"][1:]
