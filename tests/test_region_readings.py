"""Frozen answers to what one table region leaves open reach that region, alone or in an archive."""
import io
import zipfile

import pytest

from app import table_archive, table_import
from app.services import imports
from app.services.cases import ServiceError

ACCOUNT = "6217000000000001001"
OTHER = "6217000000000002002"


def _table(headings, *rows):
    return ("\n".join([",".join(headings), *(",".join(row) for row in rows)]) + "\n").encode("utf-8")


def _read(content, *, path=None, **readings):
    """The plan of one CSV, or of an archive holding it at ``path`` = (member, profile) beside another table."""
    columns, version = readings.pop("model_columns", None), readings.pop("version", True)
    if path is None:
        parsed = imports._parse(io.BytesIO(content), suffix=".csv", table_profile=imports.TABLE_PROFILE,
                                model_columns=columns, region_readings=readings, structure_reading=version)
    else:
        path, profile = path
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr(path, content)
            archive.writestr("甲/另一份.csv", ORDINARY)
        parsed = imports._parse(io.BytesIO(packed.getvalue()), suffix=".zip", model_columns=columns, region_readings=readings,
                                table_profile=profile,
                                member_isolation=table_archive.MEMBER_ISOLATION_POLICY)
    return parsed[0].attrs["table_plan"]


def _rows(plan, path):
    held = [record for record in plan["records"] if record["member_path"] == path]
    return [record["reason_code"] for record in held if record["disposition"] == "unresolved"], [
        (str(row["amount"]), str(row["trade_time"])[:10]) for row in plan["rows"]
        if row["_record_key"] in {record["record_key"] for record in held}]


def _questions(plan, path):
    [document] = [document for document in plan["documents"] if document["member_path"] == path]
    return document.get(table_import.COLUMN_QUESTIONS, [])


HEAD = ("本方账号", "交易时间", "交易金额", "收支标志", "对方账号", "交易流水号")
ORDINARY = _table(HEAD, (ACCOUNT, "2026-03-01 09:00:00", "7.00", "收入", OTHER, "N1"))
NESTED = "甲/乙/明细.csv"
# Alone, in an ordinary archive, and in one read with the rules of a directory.
PLACES = [(None, "table.csv"), ((NESTED, table_archive.PROFILE), NESTED),
          ((NESTED, table_archive.BANK_SOURCE_XLS_PROFILE), NESTED)]
places = pytest.mark.parametrize("path,member", PLACES, ids=["alone", "archive", "directory"])


@places
def test_an_admitted_column_fills_an_open_field(path, member):
    content = _table((*HEAD, "当前余额"), (ACCOUNT, "2026-03-01 09:00:00", "12.50", "收入", OTHER, "N1", "99.50"))
    assert [row["balance"] for row in _read(content, path=path)["rows"] if str(row["amount"]) == "12.50"] == [None]
    chosen = lambda basis: {(member, 1): {"balance": (7, basis)}}
    with pytest.raises(ServiceError):
        _read(content, path=path, model_columns=chosen(table_import.MODEL_COLUMN_BASIS))
    plan = _read(content, path=path, model_columns=chosen(table_import.ADMITTED_COLUMN))
    assert [str(row["balance"]) for row in plan["rows"] if str(row["amount"]) == "12.50"] == ["99.50"]
    assert [entry["basis"] for entry in plan["mapping_evidence"]
            if entry["member_path"] == member and entry["field"] == "balance"] == [table_import.MODEL_COLUMN_BASIS]


@places
@pytest.mark.parametrize("heading,word,expected", [("交易金额", "分", "12.50"), ("交易金额(账面)", "元", "1250.00")])
def test_a_unit_is_read_only_where_the_heading_leaves_it_open(path, member, heading, word, expected):
    content = _table(tuple(heading if name == "交易金额" else name for name in HEAD),
                     (ACCOUNT, "2026-03-01 09:00:00", "1250", "收入", OTHER, "N1"))
    plan = _read(content, path=path, units={(member, 1): {3: word}})
    assert _rows(plan, member) == ([], [(expected, "2026-03-01")])


def test_a_written_unit_is_never_overridden():
    content = _table(tuple("交易金额(分)" if name == "交易金额" else name for name in HEAD),
                     (ACCOUNT, "2026-03-01 09:00:00", "1250", "收入", OTHER, "N1"))
    with pytest.raises(ServiceError):
        _read(content, units={("table.csv", 1): {3: "元"}})
    assert _rows(_read(content, units={("table.csv", 1): {3: "分"}}), "table.csv")[1] == [("12.50", "2026-03-01")]


@places
def test_a_day_order_decides_only_dates_the_column_leaves_open(path, member):
    rows = [(ACCOUNT, "03/04/2026 09:00:00", "1.00", "收入", OTHER, "N1"),
            (ACCOUNT, "05/04/2026 09:00:00", "2.00", "收入", OTHER, "N2")]
    content = _table(HEAD, *rows)
    plan = _read(content, path=path)
    assert _rows(plan, member) == (["invalid_time"] * 2, [])
    assert _questions(plan, member) == [{"header_row": 1, "column_index": 2, "field": "trade_time",
                                         "reason_code": "day_month_undecided", "rows": 2}]
    for order, days in (("dmy", ["2026-04-03", "2026-04-05"]), ("mdy", ["2026-03-04", "2026-05-04"])):
        read = _read(content, path=path, day_orders={(member, 1): {2: order}})
        assert _rows(read, member) == ([], [("1.00", days[0]), ("2.00", days[1])])
    proved = _table(HEAD, *rows, (ACCOUNT, "25/04/2026 09:00:00", "3.00", "收入", OTHER, "N3"))
    with pytest.raises(ServiceError):
        _read(proved, path=path, day_orders={(member, 1): {2: "mdy"}})
    assert _rows(_read(proved, path=path, day_orders={(member, 1): {2: "dmy"}}), member)[1] == [
        ("1.00", "2026-04-03"), ("2.00", "2026-04-05"), ("3.00", "2026-04-25")]


@places
def test_a_named_header_row_opens_a_table_no_rule_recognised(path, member):
    head = tuple({"交易时间": "办理时点", "交易金额": "账面金额"}.get(name, name) for name in HEAD)
    content = _table(head, (ACCOUNT, "2026-03-01 09:00:00", "12.50", "收入", OTHER, "N1"))
    plan = _read(content, path=path)
    assert _questions(plan, member) == [{"header_row": None, "column_index": None, "field": None,
                                         "reason_code": "unknown_table", "rows": 2}]
    # The row alone gives no column a meaning.
    assert _rows(_read(content, path=path, header_rows={member: [1]}), member)[1] == []
    with pytest.raises(ServiceError):
        _read(content, path=path, header_rows={member: [9]})
    with pytest.raises(ServiceError):
        _read(ORDINARY, path=path, header_rows={member: [1]})


@places
def test_a_named_header_row_and_admitted_columns_read_the_table(path, member):
    head = tuple({"交易时间": "本笔时间戳", "交易金额": "账面金额"}.get(name, name) for name in HEAD)
    content = _table(head, (ACCOUNT, "2026-03-01 09:00:00", "12.50", "收入", OTHER, "N1"))
    plan = _read(content, path=path, header_rows={member: [1]}, model_columns={(member, 1): {
        "trade_time": (2, table_import.ADMITTED_COLUMN), "amount": (3, table_import.ADMITTED_COLUMN)}})
    assert _rows(plan, member) == ([], [("12.50", "2026-03-01")])


@pytest.mark.parametrize("readings", [
    {"units": {("别处.csv", 1): {3: "分"}}}, {"units": {("table.csv", 7): {3: "分"}}},
    {"units": {("table.csv", 1): {5: "分"}}}, {"units": {("table.csv", 1): {3: "两"}}},
    {"day_orders": {("table.csv", 7): {2: "dmy"}}}, {"day_orders": {("table.csv", 1): {1: "dmy"}}}, {"day_orders": {("table.csv", 1): {2: "ydm"}}},
    {"header_rows": {"别处.csv": [1]}},
])
def test_a_reading_that_fits_no_region_is_refused(readings):
    with pytest.raises(ServiceError):
        _read(ORDINARY, **readings)


NOTED = (*HEAD, "备注")


def _record(amount, serial, *more, when="2026-03-01 09:00:00"):
    return (ACCOUNT, when, amount, "收入", OTHER, serial, *more)


def _headed(heading, head=HEAD):
    return tuple(heading if name == "交易金额" else name for name in head)


@pytest.mark.parametrize("heading,word", [
    ("交易金额(美元)", "元"), ("交易金额(USD)", "元"), ("交易金额(港币)", "元"), ("交易金额(美分)", "分"), ("交易金额(百万元)", "万元"),
    ("交易金额(亿元)", "元"), ("交易金额(十元)", "元"), ("交易金额(厘)", "分"), ("交易金额(百万)", "万元"), ("交易金额(million)", "元"),
    *((f"交易金额({unit})", "元") for unit in (
        "新加坡元", "新西兰元", "加拿大元", "澳门元", "泰铢", "卢比", "$", "US$", "€", "£", "'000", "000", "1000", "RMB'000", "元'000",
        "W", "w元", "M", "fen", "毛", "毫", "原币", "本币", "CNH", "厘子")),
])
def test_a_scale_or_currency_the_heading_writes_is_never_answered_away(heading, word):
    content = _table(_headed(heading), _record("1250", "N1"))
    assert _rows(_read(content), "table.csv") == (["unknown_unit"], [])
    with pytest.raises(ServiceError):
        _read(content, units={("table.csv", 1): {3: word}})


@pytest.mark.parametrize("note,word,read", [
    ("金额单位：分", "元", False), ("金额单位：分", "分", True), ("金额单位：万元", "元", False), ("本表以分计", "元", False),
    ("本表以分计", "分", True), ("本表交易金额单位：美元", "元", False), ("金额单位：分，余额单位：元", "分", False),
    ("金额单位：元（'000）", "元", False), ("本表金额单位：元，尾数三位省略", "元", False), ("金额单位：$元", "元", False),
    ("金额单位：人民币元，本表金额非元", "元", False), ("本表金额单位：分", "分", True), ("金额单位(分)", "分", True),
    ("本表金额已乘100", "分", False),
])
def test_a_note_on_units_is_answered_only_by_the_unit_it_writes(note, word, read):
    """A caption that names one unit and says nothing more is that unit (单位：万元 above the payments); a note that says
    more asks. No answer about another unit than the written one is taken."""
    content = _table((note, "制表：甲"), HEAD, _record("1250", "N1"))
    alone = {"金额单位：分": "12.50", "金额单位：万元": "12500000.00", "本表金额单位：分": "12.50", "金额单位(分)": "12.50"}.get(note)
    assert _rows(_read(content), "table.csv") == (([], [(alone, "2026-03-01")]) if alone else (["unknown_unit"], []))
    held, rows = _rows(_read(content, units={("table.csv", 2): {3: word}}), "table.csv")
    assert (rows == [("12.50", "2026-03-01")]) if read else (rows == [] and held == ["conflicting_unit" if alone else "unknown_unit"])


@pytest.mark.parametrize("note", ["本行按万元计", "金额单位：万元", "本表单位：万元"])
def test_a_remark_speaks_against_no_answered_unit(note):
    """The user's ruling of 2026-12-24: a remark changes no unit and holds no row; a closing line still does."""
    rows = [_record("1250", "N1", "货款"), _record("1250", "N2", note)]
    for word, amount in (("分", "12.50"), ("元", "1250.00")):
        assert _rows(_read(_table(NOTED, *rows), units={("table.csv", 1): {3: word}}), "table.csv") == ([], [(amount, "2026-03-01")] * 2)
    closing = ("", "", "", "", "", "", "金额单位：万元")
    assert _rows(_read(_table(NOTED, *rows, closing), units={("table.csv", 1): {3: "分"}}), "table.csv")[1] == []


def test_a_note_of_another_sheet_is_not_answered_here():
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.append(list(HEAD))
    book.active.append(list(_record("1250", "N1")))
    book.create_sheet("说明").append(["本文件金额单位：万元"])
    raw = io.BytesIO()
    book.save(raw)
    for word in ("元", "万元"):
        plan = imports._parse(io.BytesIO(raw.getvalue()), suffix=".xlsx", table_profile=table_import.VOUCHER_REFERENCE_PROFILE,
                              region_readings={"units": {("worksheets/0001", 1): {3: word}}})[0].attrs["table_plan"]
        assert list(plan["rows"]) == []


def test_the_balance_needs_its_own_answer():
    head = (*HEAD, "账户余额")
    for preamble, row in (((), 1), ((("本表金额单位：分", "制表：甲"),), 2)):
        content = _table(*preamble, head, _record("1250", "N1", "9950")) if preamble else _table(head, _record("1250", "N1", "9950"))
        with pytest.raises(ServiceError):
            _read(content, units={("table.csv", row): {3: "分"}})
        [read] = _read(content, units={("table.csv", row): {3: "分", 7: "分"}})["rows"]
        assert (str(read["amount"]), str(read["balance"])) == ("12.50", "99.50")


def test_the_same_headings_again_need_the_same_answer():
    content = _table(HEAD, _record("1250", "N1"), HEAD, _record("1250", "N2"))
    with pytest.raises(ServiceError):
        _read(content, units={("table.csv", 1): {3: "分"}})
    plan = _read(content, units={("table.csv", 1): {3: "分"}, ("table.csv", 3): {3: "分"}})
    assert [amount for amount, _ in _rows(plan, "table.csv")[1]] == ["12.50", "12.50"]


def test_an_order_another_region_disproves_is_refused():
    row = lambda day, serial: _record("1.00", serial, when=f"{day} 09:00:00")
    content = _table(HEAD, row("03/04/2026", "N1"), HEAD, row("25/04/2026", "N2"))
    with pytest.raises(ServiceError):
        _read(content, day_orders={("table.csv", 1): {2: "mdy"}})
    plan = _read(content, day_orders={("table.csv", 1): {2: "dmy"}})
    assert [day for _, day in _rows(plan, "table.csv")[1]] == ["2026-04-03", "2026-04-25"]


UNREAD = tuple({"交易时间": "本笔时间戳", "交易金额": "账面金额"}.get(name, name) for name in NOTED)
CHOSEN = {"trade_time": (2, table_import.ADMITTED_COLUMN), "amount": (3, table_import.ADMITTED_COLUMN)}


def test_each_named_header_row_bounds_the_notes_of_its_region():
    content = _table(UNREAD, _record("5.00", "N0", ""), UNREAD, _record("6.00", "N1", ""), _record("7.00", "N2", "金额单位：万元"))
    plan = _read(content, header_rows={"table.csv": [1, 3]},
                 model_columns={("table.csv", 1): CHOSEN, ("table.csv", 3): CHOSEN})
    # A remark in a posting speaks for no region; a line of its own does, for its own region only.
    assert [amount for amount, _day in _rows(plan, "table.csv")[1]] == ["5.00", "6.00", "7.00"]
    content = _table(UNREAD, _record("5.00", "N0", ""), UNREAD, _record("6.00", "N1", ""), ("金额单位：万元", "", "", "", "", "", ""))
    plan = _read(content, header_rows={"table.csv": [1, 3]},
                 model_columns={("table.csv", 1): CHOSEN, ("table.csv", 3): CHOSEN})
    assert "6.00" not in [amount for amount, _day in _rows(plan, "table.csv")[1]]


@pytest.mark.parametrize("when,amount", [
    ("2026-03-01 09:00:00", "5.00"), ("20260301 090000", "5.00"), ("03/04/26", "5.00"), ("1-Mar-2026", "5.00"),
    ("2026-03-01 上午9:00", "5.00-"), ("2026-03-01 09:00:00星期日", "5.00CR"), ("2026-03-01 09:00:00", "CNY5.00"),
])
def test_a_record_above_a_named_header_row_stays_open(when, amount):
    content = _table(_record(amount, "N0", "", when=when), UNREAD, _record("7.00", "N2", ""))
    before = _rows(_read(content), "table.csv")
    plan = _read(content, header_rows={"table.csv": [2]}, model_columns={("table.csv", 2): CHOSEN})
    assert before[0] == ["unknown_table"] * 3
    assert _rows(plan, "table.csv") == (["unknown_table"], [("7.00", "2026-03-01")])


def test_a_record_is_no_header_row():
    content = _table(UNREAD, _record("5.00", "N0", ""), _record("6.00", "N1", ""), _record("7.00", "N2", ""))
    with pytest.raises(ServiceError):
        _read(content, header_rows={"table.csv": [3]})


def test_two_columns_on_two_scales_are_left_to_the_rules():
    head = (*HEAD, "账户余额")
    note = ("金额单位：分，余额单位：元", "制表：甲")
    for units in ({3: "元", 7: "分"}, {3: "分", 7: "元"}):
        assert _rows(_read(_table(note, head, _record("1250", "N1", "9950")), units={("table.csv", 2): units}), "table.csv")[1] == []
    head = (*HEAD, "账户余额(元)")
    assert _rows(_read(_table(("本表以分计", "制表：甲"), head, _record("1250", "N1", "9950")),
                       units={("table.csv", 2): {3: "分"}}), "table.csv")[1] == []


BASE_NOTES = ("单位：元", "金额单位：元", "金额单位：人民币元", "（金额单位：元）", "单位 元", "金额：元", "本表金额为元", "以元为单位", "人民币：元", "元")


@places
@pytest.mark.parametrize("note", [*BASE_NOTES, "金额单位：RMB'000", "单位：W", "合计：1250.00元", "以百万计"])
@pytest.mark.parametrize("place", ["above", "below"])
def test_a_unit_written_outside_the_records_holds_another_answer(path, member, note, place):
    table, line = (HEAD, _record("1250", "N1")), (note, "制表：甲")
    content, row = (_table(line, *table), 2) if place == "above" else (_table(*table, line), 1)
    assert _rows(_read(content, path=path, units={(member, row): {3: "分"}}), member)[1] == []


@places
@pytest.mark.parametrize("note", [*BASE_NOTES, "开户行：某某分行", "单位名称：合成百货", "币种：人民币"])
def test_text_that_writes_the_answered_unit_or_none_leaves_the_answer(path, member, note):
    content = _table((note, "制表：甲"), HEAD, _record("1250", "N1"))
    plan = _read(content, path=path, units={(member, 2): {3: "元"}})
    assert [amount for amount, _ in _rows(plan, member)[1]] == ["1250.00"]


@places
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("written,word", [("分", "元"), ("万元", "元"), ("美分", "分"), ("元", "分")])
def test_a_unit_column_that_writes_another_unit_holds_its_blank_rows(path, member, written, word, first):
    rows = [(*_record("1250", "N1"), written), (*_record("1250", "N2"), "")]
    content = _table((*HEAD, "金额单位"), *(rows if first else rows[::-1]))
    assert _rows(_read(content, path=path, units={(member, 1): {3: word}}), member)[1] == []


@places
@pytest.mark.parametrize("figures", [("1250元", "1250"), ("1250", "1250元")])
def test_a_figure_that_says_yuan_puts_its_column_on_no_other_scale(path, member, figures):
    content = _table(HEAD, *(_record(figure, f"N{i}") for i, figure in enumerate(figures)))
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member)[1] == []
    assert len(_rows(_read(content, path=path, units={(member, 1): {3: "元"}}), member)[1]) == 2


@places
def test_a_unit_above_the_first_of_two_regions_holds_both(path, member):
    content = _table(("单位：元", "制表：甲"), HEAD, _record("1", "N1"), HEAD, _record("2", "N2"))
    assert _rows(_read(content, path=path, units={(member, row): {3: "分"} for row in (2, 4)}), member)[1] == []


def test_what_a_member_writes_on_units_is_read_once_for_all_its_pages(monkeypatch):
    reads, read = [], table_import._unit_speech
    monkeypatch.setattr(table_import, "_unit_speech", lambda *args: reads.append(1) or read(*args))
    pages = [line for page in range(30) for line in (HEAD, _record("1250", f"N{page}"))]
    plan = _read(_table(*pages), units={("table.csv", 2 * page + 1): {3: "分"} for page in range(30)})
    assert len(reads) == 1 and [amount for amount, _ in _rows(plan, "table.csv")[1]] == ["12.50"] * 30


@pytest.mark.parametrize("order", ["dmy", "mdy"])
def test_a_column_that_proves_both_orders_takes_no_answer(order):
    row = lambda day, serial: _record("1.00", serial, when=f"{day} 09:00:00")
    content = _table(HEAD, row("03/04/2026", "N1"), HEAD, row("25/04/2026", "N2"), row("04/25/2026", "N3"))
    with pytest.raises(ServiceError):
        _read(content, day_orders={("table.csv", 1): {2: order}})


def test_text_above_a_named_header_row_is_no_record():
    content = _table(("账号", ACCOUNT, "起始日期", "2026-03-01", "", "", ""), UNREAD, _record("5.00", "N0", ""))
    plan = _read(content, header_rows={"table.csv": [2]}, model_columns={("table.csv", 2): CHOSEN})
    assert _rows(plan, "table.csv")[1] == [("5.00", "2026-03-01")]


def test_the_open_columns_of_a_long_table_are_bounded():
    rows = [line for n in range(700) for line in (_headed("交易金额(美元)"), _record("1.00", f"N{n}"))]
    [document] = _read(_table(*rows))["documents"]
    assert len(document[table_import.COLUMN_QUESTIONS]) == table_import._MAX_COLUMN_QUESTIONS
    assert document[table_import.COLUMN_QUESTIONS + "_omitted"] == 700 - table_import._MAX_COLUMN_QUESTIONS


@places
@pytest.mark.parametrize("line", [
    ("金额单位：万元", "2026-03-31 00:00:00", "", "", "", ""), ("以上金额均为万元", "", "1250", "", "", ""),
    ("金额单位：百万元", "", "1250", "", "", ""), ("金额单位：万元", "2026-03-31 00:00:00", "1250", "", "", "合计"),
    ("合计", "2026-03-31 00:00:00", "1250", "", "", "计量单位：百万元")])
def test_a_note_standing_in_the_time_or_money_column_counts_for_the_whole_table(path, member, line):
    content = _table(HEAD, _record("1250", "N1"), _record("1300", "N2"), line)
    reasons, rows = _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member)
    assert rows == [] and reasons.count("unknown_unit") >= 2


@places
@pytest.mark.parametrize("line", [
    ("金额单位：分", "2026-03-31 00:00:00", "", "", "", ""), ("制表日期", "2026-03-31 00:00:00", "", "", "", "")])
def test_such_a_note_that_agrees_or_names_no_unit_leaves_the_answer(path, member, line):
    content = _table(HEAD, _record("1250", "N1"), line)
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member)[1] == [("12.50", "2026-03-01")]


def test_the_text_of_a_whole_record_is_no_note():
    content = _table(NOTED, _record("1250", "N1", "报销100元"), _record("1300", "N2", "单位往来"))
    assert len(_rows(_read(content, units={("table.csv", 1): {3: "分"}}), "table.csv")[1]) == 2


def test_an_archive_member_read_again_for_its_reversals_keeps_its_own_answer(monkeypatch):
    from test_table_cancellations import COLUMNS, transaction

    def member(ours):
        lines = [transaction(**{"交易金额": "100", "交易余额": "10000"}),
                 transaction(**{"交易时间": "2026-01-01 10:01:00", "交易金额": "1000", "交易余额": "9000",
                                "交易流水号": "SYN-PAIR1"}),
                 # The reversal names another number: the pairing leaves it and the member is read again.
                 transaction(**{"交易时间": "2026-01-01 10:02:00", "交易金额": "-1000", "交易余额": "10000",
                                "摘要说明": "冲正", "交易流水号": "SYN-Q1"})]
        return _table(COLUMNS, *[[line[name] for name in COLUMNS] for line in lines[:3 if ours else 1]])
    parse, again = table_import.parse, []

    def watched(*args, **options):
        if options.get("_amount_sign_overrides") is not None:
            again.append(table_import._member_path("table.csv"))
        return parse(*args, **options)
    monkeypatch.setattr(table_import, "parse", watched)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr(NESTED, member(True))
        archive.writestr("丙/明细.csv", member(False))
    answer = {COLUMNS.index(name) + 1: "分" for name in ("交易金额", "交易余额")}
    plan = imports._parse(io.BytesIO(packed.getvalue()), suffix=".zip", table_profile=table_archive.PROFILE,
                          region_readings={"units": {(NESTED, 1): answer}},
                          member_isolation=table_archive.MEMBER_ISOLATION_POLICY)[0].attrs["table_plan"]
    assert again == [NESTED], "only this shape's member is read again, under its own path"
    assert _rows(plan, NESTED) == ([], [("1.00", "2026-01-01")])
    assert [record["reason_code"] for record in plan["records"] if record["member_path"] == NESTED] == [
        "transaction_valid", "reversal_pair", "reversal_pair"]
    assert _rows(plan, "丙/明细.csv") == ([], [("100.00", "2026-01-01")])


CURRENCY = (*HEAD, "币种")


@places
@pytest.mark.parametrize("written", ["CNY", "人民币", "RMB", ""])
def test_a_currency_column_that_names_the_currency_says_nothing_of_the_unit(path, member, written):
    content = _table(CURRENCY, _record("1250", "N1", written), _record("1300", "N2", written))
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member) == (
        [], [("12.50", "2026-03-01"), ("13.00", "2026-03-01")])


@places
@pytest.mark.parametrize("written", ["万元", "元", "人民币元", "千元", "角"])
def test_a_unit_written_in_the_currency_column_still_counts(path, member, written):
    for other in (written, "CNY"):
        content = _table(CURRENCY, _record("1250", "N1", other), _record("1300", "N2", written))
        # Written in one row, it speaks for the table: no row is read on the answered scale.
        assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member)[1] == []


@places
@pytest.mark.parametrize("note", ["CNY", "人民币元"])
def test_a_currency_in_a_remark_holds_no_answered_unit_and_one_below_the_table_does(path, member, note):
    content = _table(NOTED, _record("1250", "N1", note))
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member) == ([], [("12.50", "2026-03-01")])
    content = _table(NOTED, _record("1250", "N1", ""), ("", "", "", "", "", "", f"单位：{note}"))
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member)[1] == []


@places
@pytest.mark.parametrize("heading", ["交易金额(单位)", "交易金额（单位：）"])
def test_a_heading_that_only_announces_a_unit_is_open_and_no_more(path, member, heading):
    head = tuple(heading if name == "交易金额" else name for name in HEAD)
    content = _table(head, _record("1250", "N1"))
    # Without an answer it stays held: it is no yuan by default.
    assert _rows(_read(content, path=path), member) == (["unknown_unit"], [])
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member) == ([], [("12.50", "2026-03-01")])
    # A note that gives another unit still wins over the answer.
    noted = _table(("金额单位：万元", "制表：甲"), head, _record("1250", "N1"))
    try:
        assert _rows(_read(noted, path=path, units={(member, 2): {3: "分"}}), member)[1] == []
    except ServiceError as error:
        assert error.code == "column_decision_invalid"


@places
@pytest.mark.parametrize("heading", ["交易金额()", "交易金额(单位百万)", "交易金额(单位:美元)", "交易金额(单位:百万元)", "交易金额("])
def test_a_unit_place_that_writes_anything_unread_still_refuses(path, member, heading):
    content = _table(tuple(heading if name == "交易金额" else name for name in HEAD), _record("1250", "N1"))
    with pytest.raises(ServiceError):
        _read(content, path=path, units={(member, 1): {3: "分"}})


@places
@pytest.mark.parametrize("line", [("", "", "金额单位：万元", "", "", ""), ("", "以上金额均为万元", "", "", "", ""),
                                  ("", "2026-03-31 00:00:00", "单位：万元", "", "", ""), ("", "单位：万元", "1250", "", "", "")])
def test_a_note_written_inside_the_money_or_time_column_is_read(path, member, line):
    content = _table(HEAD, _record("1250", "N1"), line)
    assert _rows(_read(content, path=path, units={(member, 1): {3: "分"}}), member)[1] == []


def test_a_figure_that_says_yuan_still_agrees_with_yuan():
    content = _table(tuple("交易金额(账面)" if name == "交易金额" else name for name in HEAD),
                     _record("1250", "N1"), _record("1300元", "N2"))
    assert ("1250.00", "2026-03-01") in _rows(_read(content, units={("table.csv", 1): {3: "元"}}), "table.csv")[1]


@pytest.mark.parametrize("cell", ["人民币元", "人民幣元"])
def test_a_yuan_written_in_the_currency_column_is_a_unit_in_either_script(cell):
    from app import table_import
    assert not table_import._names_currency(cell) and table_import._names_currency("人民币")


@pytest.mark.parametrize("heading,booked", [
    ("款项", ["5.00", "7.00"]), ("款项(元)", ["5.00", "7.00"]), ("款项(万元)", ["50000.00", "70000.00"]), ("款项万元", ["50000.00", "70000.00"]),
    ("款项人民币", ["5.00", "7.00"]), ("款项：元", ["5.00", "7.00"]), ("款项-元", ["5.00", "7.00"]), ("转账元", ["5.00", "7.00"]),
    ("款项人民币元", ["5.00", "7.00"]), ("款项(人民币)", ["5.00", "7.00"]), ("款项(本币)", ["5.00", "7.00"]), ("参加元旦款项", ["5.00", "7.00"]),
    ("外币折人民币款项", ["5.00", "7.00"]),
    *((heading, []) for heading in ("款项(美元)", "款项(千)", "款项(USD)", "款项美元", "款项(单位)", "美元款项", "款项(US$)", "款项($)", "款项(HK$)", "款项USD",
                                    "款项(k)", "款项万", "万元款项", "款项亿元", "款项百万元", "款项(千美元)", "款项澳大利亚元", "款项新币元"))])
def test_a_named_amount_column_is_read_on_the_scale_its_heading_writes(heading, booked):
    """A unit or a currency the rules do not read holds the rows; it is never taken for yuan."""
    head = tuple({"交易时间": "本笔时间戳", "交易金额": heading}.get(name, name) for name in NOTED)
    content = _table(head, _record("5.00", "N0", ""), _record("7.00", "N1", ""))
    try:
        plan = _read(content, header_rows={"table.csv": [1]}, model_columns={("table.csv", 1): {
            "trade_time": (2, "manual_override"), "amount": (3, "manual_override")}})
    except ServiceError:
        assert not booked
        return
    assert [amount for amount, _day in _rows(plan, "table.csv")[1]] == booked


def test_an_opened_heading_is_refused_above_a_second_table():
    other = ("账号", "户名", "币种", "账户余额", "余额日期", "", "")
    content = _table(UNREAD, _record("5.00", "N0", ""), other, (ACCOUNT, "合成", "人民币", "9.00", "2026-03-01", "", ""))
    with pytest.raises(ServiceError):
        _read(content, header_rows={"table.csv": [1]}, model_columns={("table.csv", 1): CHOSEN})


@pytest.mark.parametrize("note", ["本表金额单位为万元", "金额单位：万元", "漏万，金额单位见附页"])
def test_a_broken_postings_remark_speaks_neither_before_an_answer_nor_after(note):
    broken = (ACCOUNT, "", "", "收入", OTHER, "N9", note)
    content = _table(NOTED, _record("1250", "N1", ""), broken, _record("1250", "N2", ""))
    assert _rows(_read(content), "table.csv")[1] == [("1250.00", "2026-03-01")] * 2
    for word, amount in (("元", "1250.00"), ("分", "12.50"), ("万元", "12500000.00")):
        assert _rows(_read(content, units={("table.csv", 1): {3: word}}), "table.csv")[1] == [(amount, "2026-03-01")] * 2


@pytest.mark.parametrize("note", ["本表金额单位为万元", "金额单位：万元", "漏万，金额单位见附页"])
@pytest.mark.parametrize("word,amount", [("元", "1250.00"), ("分", "12.50"), ("万元", "12500000.00")])
def test_the_answer_settles_the_line_it_was_asked_about(note, word, amount):
    """The remark of a broken line asks nothing (user ruling of 2026-12-24); whatever unit is answered, its words do
    not weigh against it."""
    broken = (ACCOUNT, "", "", "", "", "", note)
    content = _table(NOTED, _record("1250", "N1", ""), broken, _record("1250", "N2", ""))
    held, booked = _rows(_read(content), "table.csv")
    assert booked == [("1250.00", "2026-03-01")] * 2 and "unknown_unit" not in held
    assert _rows(_read(content, units={("table.csv", 1): {3: word}}), "table.csv")[1] == [(amount, "2026-03-01")] * 2


@pytest.mark.parametrize("line", [(ACCOUNT, "期末余额", "", "", "", "", "金额单位：万元"), (ACCOUNT, "", "", "", "", "金额单位：万元", "")],
                         ids=["footer", "outside the remarks"])
def test_a_unit_no_party_wrote_must_agree_with_the_answer(line):
    content = _table(NOTED, _record("1250", "N1", ""), line)
    assert _rows(_read(content), "table.csv")[1] == [] == _rows(_read(content, units={("table.csv", 1): {3: "元"}}), "table.csv")[1]
    assert _rows(_read(content, units={("table.csv", 1): {3: "万元"}}), "table.csv")[1] == [("12500000.00", "2026-03-01")]


@pytest.mark.parametrize("line", [(ACCOUNT, "", "", "", "", ""), ("合计", "", "2500", "", "", ""), ("", "", "", "", "", "")], ids=["broken", "total", "alone"])
def test_a_line_speaking_of_itself_holds_only_itself_answered_or_not(line):
    content = _table(NOTED, _record("1250", "N1", ""), (*line, "本笔金额以万元列示"), _record("1250", "N2", ""))
    for units in ({}, {"units": {("table.csv", 1): {3: "元"}}}):
        assert _rows(_read(content, **units), "table.csv")[1] == [("1250.00", "2026-03-01")] * 2


@pytest.mark.parametrize("heading, beside, booked", [
    ("外币款项", None, []), *(("原币款项", beside, []) for beside in (
        "记账汇率", "原币别", "折算率", "兑换率", "牌价", "Exchange Rate", "折合金额", "等值金额", "折美元", "美元", "USD", "入账金额", "RMB", "换算率", "入账额", "扣款", "Balance USD",
        "Value_USD")),
    *(("原币款项", beside, [("5.00", "CNY"), ("7.00", "CNY")]) for beside in (None, "汇款附言", "汇入行", "存折号", "原币余额"))])
def test_a_foreign_amount_column_needs_the_currency_the_table_writes(heading, beside, booked):
    """外币 says it is not yuan. 原币 states no currency, and none stated is yuan, unless another heading speaks of one."""
    head = tuple({"交易时间": "本笔时间戳", "交易金额": heading}.get(name, name) for name in NOTED)
    chosen = {("table.csv", 1): {"trade_time": (2, "manual_override"), "amount": (3, "manual_override")}}
    rows = _record("5.00", "N0", ""), _record("7.00", "N1", "")
    names, lines = (head, rows) if beside is None else ((*head, beside), [(*row, "1") for row in rows])
    plan = _read(_table(names, *lines), header_rows={"table.csv": [1]}, model_columns=chosen)
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == booked
    plan = _read(_table((*head, "币种"), *((*row, "USD") for row in rows)), header_rows={"table.csv": [1]}, model_columns=chosen)
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == [("5.00", "USD"), ("7.00", "USD")]


def test_a_blank_currency_is_not_yuan_where_the_row_states_another_sum():
    head = (*tuple({"交易时间": "本笔时间戳", "交易金额": "原币款项"}.get(name, name) for name in NOTED), "币种", "折人民币金额")
    rows = [(*_record("100.00", "N0", ""), "", "720.00"), (*_record("50.00", "N1", ""), "USD", "360.00")]
    plan = _read(_table(head, *rows), header_rows={"table.csv": [1]},
                 model_columns={("table.csv", 1): {"trade_time": (2, "manual_override"), "amount": (3, "manual_override")}})
    assert [(str(row["amount"]), row["currency"]) for row in plan["rows"]] == [("50.00", "USD")]


def test_the_reading_before_still_holds_an_original_amount_without_a_currency():
    head = tuple({"交易时间": "本笔时间戳", "交易金额": "原币款项"}.get(name, name) for name in NOTED)
    chosen = {("table.csv", 1): {"trade_time": (2, "manual_override"), "amount": (3, "manual_override")}}
    booked = [_read(_table(head, _record("5.00", "N0", "")), header_rows={"table.csv": [1]}, model_columns=chosen, version=version)["rows"]
              for version in (17, 18)]
    assert [len(rows) for rows in booked] == [0, 1]


@pytest.mark.parametrize("heading,cells,booked", [
    ("外币款项", ("USD", ""), ["USD"]), ("原币款项", ("USD", ""), ["USD", "CNY"]), ("折人民币款项", ("USD", "USD"), []), ("外币折人民币款项", ("USD", "CNY"), ["CNY"]),
    ("本币款项", ("USD", ""), ["CNY"]), ("款项", ("USD", ""), ["USD", "CNY"])])
def test_the_currency_a_chosen_heading_names_is_not_overruled_by_the_column(heading, cells, booked):
    head = (*tuple({"交易时间": "本笔时间戳", "交易金额": heading}.get(name, name) for name in NOTED), "币种")
    plan = _read(_table(head, *((*_record(f"{n}.00", f"N{n}", ""), cell) for n, cell in enumerate(cells, 1))), header_rows={"table.csv": [1]},
                 model_columns={("table.csv", 1): {"trade_time": (2, "manual_override"), "amount": (3, "manual_override")}})
    assert [row["currency"] for row in plan["rows"]] == booked
