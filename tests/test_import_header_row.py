"""The heading row of a table no rule recognised, from the whole table or not at all. Synthetic rows."""
from decimal import Decimal
import io

from openpyxl import Workbook
import pytest

from app import db, table_import
from app.services.decisions import import_queue, import_readings
from test_automatic_table_import import preview
from test_decisions_import_queue import asked_column, models, staged  # noqa: F401
from test_folder_evidence import complete

HEAD = ["交易时间", "本方账号", "对方账号", "收支标志", "交易金额", "余额", "摘要"]
ROWS = [["2026-01-01 10:01:00", "SYN-A", "SYN-B", "支出", "10.00", "90.00", "货款"],
        ["2026-01-01 10:02:00", "SYN-A", "SYN-C", "收入", "30.00", "120.00", "退款"],
        ["2026-01-01 10:03:00", "SYN-A", "SYN-B", "支出", "5.50", "114.50", "运费"]]
TOTAL = ["合计", "", "", "", "45.50", "", ""]


def _head(**renamed):
    return [renamed.get(name, name) for name in HEAD]


AMOUNT, TIME = _head(交易金额="本次数额"), _head(交易时间="本笔时间戳")


def _read(*lines):
    return import_readings.header_row(
        {number: dict(enumerate(line, 1)) for number, line in enumerate(lines, 1)}, table_import.VOUCHER_REFERENCE_PROFILE)


@pytest.mark.parametrize("head", [AMOUNT, TIME], ids=["amount", "time"])
@pytest.mark.parametrize("above", [0, 1, 3])
def test_a_heading_the_whole_table_bears_out_is_found_under_its_notes(head, above):
    assert _read(*[["合成说明"]] * above, head, *ROWS) == above + 1


@pytest.mark.parametrize("lines", [
    [["交易信息", "", "账户信息", "", "金额信息", "", ""], AMOUNT, *ROWS],
    [AMOUNT, ROWS[0], AMOUNT, *ROWS[1:]],
    [AMOUNT, *ROWS, TOTAL],
    [AMOUNT, *ROWS, ["本页合计", "45.50"]],
    [AMOUNT, *ROWS, [], ["另一张表"], TIME, *ROWS],
    [AMOUNT, *ROWS, [], ["账号", "户名", "开户行", "状态", "备注"], ["SYN-A", "合成", "合成行", "正常", ""]],
    [ROWS[0], AMOUNT, *ROWS[1:]],
    [AMOUNT],
], ids=["two-level", "repeated", "total", "short-total", "second-table", "account-table", "row-above", "no-rows"])
def test_anything_but_one_plain_table_stays_open(lines):
    assert _read(*lines) is None


def test_a_row_that_breaks_the_reading_or_the_balance_leaves_it_open():
    for column, text in ((0, "待定"), (4, "若干"), (4, "10.01"), (3, "其他"), (4, "")):
        rows = [list(row) for row in ROWS]
        rows[1][column] = text
        assert _read(AMOUNT, *rows) is None


def test_two_columns_that_could_both_be_meant_leave_it_open():
    head, rows = [*AMOUNT, "账面数额"], [[*row, row[4]] for row in ROWS]
    assert _read(head, *rows) is None


@pytest.mark.parametrize("head", [HEAD, _head(交易金额="数字"), _head(交易金额="对方余额"), _head(交易金额="本次数额(美元)"),
                                  _head(交易金额="本次数额", 交易时间="本笔时间戳")])
def test_no_missing_column_or_none_that_could_be_it_is_no_heading(head):
    assert _read(head, *ROWS) is None


def _csv(*lines):
    return "\n".join(",".join(line) for line in lines).encode() + b"\n"


def _xlsx(*lines):
    book = Workbook()
    for line in lines:
        book.active.append(line)
    kept = io.BytesIO()
    book.save(kept)
    return kept.getvalue()


# A CSV alone whose amount heading is unread is not here: the parser keeps such a file as
# source rows only (csv_physical_source_only) before this rule is reached.
@pytest.mark.parametrize("field, head, column, form", [
    ("amount", AMOUNT, 5, "xlsx"), ("amount", AMOUNT, 5, "zip"),
    ("trade_time", TIME, 1, "csv"), ("trade_time", TIME, 1, "xlsx"), ("trade_time", TIME, 1, "zip")])
def test_a_table_without_a_known_heading_is_opened_asked_and_booked(
        client, make_case, models, monkeypatch, field, head, column, form):
    from test_import_assessed_fields import _adopt, _calibrate, _zip

    models[1]["answer"] = lambda _role, text: (
        (field, 0.95) if asked_column(text) == f"C{column}" else ("NONE", 0.99))
    _calibrate(client, monkeypatch, "amount__chain_closed", "trade_time__whole_column")
    case = make_case()
    content = {"csv": _csv, "xlsx": _xlsx, "zip": lambda *lines: _zip({"甲/明细.csv": _csv(*lines)})}[form](head, *ROWS)
    view = preview(client, case, content, filename=f"合成.{form}")
    # The heading row alone books nothing.
    assert view["table_summary"]["accepted"] == 0
    assert view["table_summary"]["documents"][0]["header_rows"] == [1]
    assert import_queue.settle(client.app, 10)
    [decision] = staged(client, case, view).raise_for_status().json()["decisions"]
    assert (decision["field"], decision["column"], decision["admission"]) == (field, column, "auto")
    ready = _adopt(client, case, view, [decision]).raise_for_status().json()
    job = complete(client, case, ready, ready=True)
    assert job["stage"] == "done" and job["result"]["ok"] == 3
    rows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
    assert sorted((r["trade_time"], r["amount"], r["balance"]) for r in rows) == [(r[0], r[4], r[5]) for r in ROWS]


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
@pytest.mark.parametrize("lines", [[AMOUNT, *ROWS, TOTAL], [AMOUNT, ROWS[0], AMOUNT, *ROWS[1:]]])
def test_an_open_table_stays_whole_and_books_nothing(client, make_case, lines, packed):
    from test_import_assessed_fields import _zip

    case = make_case()
    view = preview(client, case, _zip({"明细.csv": _csv(*lines)}) if packed else _csv(*lines),
                   filename="合成.zip" if packed else "合成.csv")
    summary = view["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (0, len(lines))
    assert summary["documents"][0]["header_rows"] == []
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    assert "unrecognized_members" not in stored["request_json"]
    job = complete(client, case, view)
    assert job["stage"] in ("done", "error") and not db.q_raw("select 1 from flows")


@pytest.mark.parametrize("change", ["parser", "original"])
def test_a_heading_row_is_bound_to_its_original_and_parser(client, make_case, monkeypatch, change):
    kept = import_queue._stage

    def altered(case_id, import_id, revision, position, decision):
        if change == "parser":
            decision["proof"]["parser"] = "another"
        else:
            decision["scope"]["source_sha256"] = "0" * 64
        kept(case_id, import_id, revision, position, decision)
    monkeypatch.setattr(import_queue, "_stage", altered)
    view = preview(client, make_case(), _csv(TIME, *ROWS))
    assert view["table_summary"]["documents"][0]["header_rows"] == []
    assert not db.q_raw("select 1 from import_column_decisions")


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "archive"])
def test_a_heading_is_found_while_a_unit_is_still_open(client, make_case, packed):
    from test_import_assessed_fields import _zip
    from test_import_readings import _rows

    # The amount is known by name but not its unit, and the time is not known at all.
    head = _head(交易时间="本笔时间戳", 交易金额="交易金额(单位)")
    content = _csv(head, *_rows(scale=100))
    case = make_case()
    view = preview(client, case, _zip({"明细.csv": content}) if packed else content,
                   filename="合成.zip" if packed else "合成.csv")
    # The time column is still a question: nothing is booked, and the upload goes on as it did before.
    assert view["table_summary"]["documents"][0]["header_rows"] == [1]
    assert view["table_summary"]["accepted"] == 0 and view["table_summary"]["unresolved"] == 24
    assert not db.q_raw("select 1 from flows")


def test_the_scales_the_headings_name_are_used_and_a_wrong_one_leaves_it_open():
    rows = [[*row[:5], str(Decimal(row[5]) / 100), row[6]] for row in ROWS]
    named = _head(交易时间="本笔时间戳", 余额="余额(万元)")
    assert _read(named, *[[*row[:5], f"{Decimal(row[5]) / 10000:f}", row[6]] for row in ROWS]) == 1
    assert _read(named, *rows) is None
    broken = [list(row) for row in ROWS]
    broken[1][4] = "31.00"
    assert _read(_head(交易时间="本笔时间戳", 交易金额="交易金额(单位)"), *broken) is None
