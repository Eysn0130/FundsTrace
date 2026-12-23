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
    columns = readings.pop("model_columns", None)
    if path is None:
        parsed = imports._parse(io.BytesIO(content), suffix=".csv", table_profile=imports.TABLE_PROFILE,
                                model_columns=columns, region_readings=readings)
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
    content = _table((*HEAD, "本次余额"), (ACCOUNT, "2026-03-01 09:00:00", "12.50", "收入", OTHER, "N1", "99.50"))
    assert [row["balance"] for row in _read(content, path=path)["rows"] if str(row["amount"]) == "12.50"] == [None]
    chosen = lambda basis: {(member, 1): {"balance": (7, basis)}}
    with pytest.raises(ServiceError):
        _read(content, path=path, model_columns=chosen(table_import.MODEL_COLUMN_BASIS))
    plan = _read(content, path=path, model_columns=chosen(table_import.ADMITTED_COLUMN))
    assert [str(row["balance"]) for row in plan["rows"] if str(row["amount"]) == "12.50"] == ["99.50"]
    assert [entry["basis"] for entry in plan["mapping_evidence"]
            if entry["member_path"] == member and entry["field"] == "balance"] == [table_import.MODEL_COLUMN_BASIS]


@places
@pytest.mark.parametrize("heading,word,expected", [("交易金额", "分", "12.50"), ("交易金额(厘子)", "元", "1250.00")])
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
    head = tuple({"交易时间": "办理时点", "交易金额": "本次数额"}.get(name, name) for name in HEAD)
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
    head = tuple({"交易时间": "本笔时间戳", "交易金额": "本次数额"}.get(name, name) for name in HEAD)
    content = _table(head, (ACCOUNT, "2026-03-01 09:00:00", "12.50", "收入", OTHER, "N1"))
    plan = _read(content, path=path, header_rows={member: [1]}, model_columns={(member, 1): {
        "trade_time": (2, table_import.ADMITTED_COLUMN), "amount": (3, table_import.ADMITTED_COLUMN)}})
    assert _rows(plan, member) == ([], [("12.50", "2026-03-01")])


@pytest.mark.parametrize("readings", [
    {"units": {("别处.csv", 1): {3: "分"}}}, {"units": {("table.csv", 7): {3: "分"}}},
    {"units": {("table.csv", 1): {5: "分"}}}, {"units": {("table.csv", 1): {3: "两"}}},
    {"day_orders": {("table.csv", 7): {2: "dmy"}}}, {"day_orders": {("table.csv", 1): {2: "ydm"}}},
    {"header_rows": {"别处.csv": [1]}},
])
def test_a_reading_that_fits_no_region_is_refused(readings):
    with pytest.raises(ServiceError):
        _read(ORDINARY, **readings)
