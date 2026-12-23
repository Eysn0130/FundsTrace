"""Purposes of the columns outside the ledger: read from the heading, checked against every cell, chosen by the user."""
import io

import openpyxl
import pytest

from app import db
from app.services import import_column_purposes as purposes
from test_automatic_table_import import preview
from test_folder_evidence import complete

HEADINGS = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "IP地址", "MAC地址", "设备号", "终端号", "柜员号",
            "交易网点", "打印日期", "自定义栏"]
ROWS = [
    ["2046-04-15 08:01:00", "SYN-OWN-1", "SYN-PEER-1", "出", "5.11", "CNY", "10.0.0.1", "00-1A-2B-3C-4D-5E", "SYN-DEV-1", "T001",
     "0012", "合成支行", "2046-04-15", "甲"],
    ["2046-04-15 08:02:00", "SYN-OWN-1", "SYN-PEER-2", "进", "7.22", "CNY", "2001:db8::1", "001a2b3c4d5f", "SYN-DEV-2", "T002",
     "0013", "合成支行", "2046/4/15", "乙"],
    ["2046-04-15 08:03:00", "SYN-OWN-1", "SYN-PEER-3", "出", "9.33", "CNY", "", "-", "", "T003", "0014", "合成二支行", "20460415", ""],
]


def csv_bytes(rows=ROWS, headings=HEADINGS):
    return "\n".join(",".join(row) for row in [headings, *rows]).encode()


def imported(client, case, content, filename="synthetic.csv"):
    view = preview(client, case, content, filename)
    job = complete(client, case, view, ready=True)
    assert job["stage"] == "done", job
    return job["result"]["source_id"], job["result"]["table_summary"]["members"][0]["member_path"]


def read(client, case, source, member):
    response = client.get(f"/api/v1/cases/{case}/imports/{source}/column-purposes", params={"member_path": member})
    assert response.status_code == 200, response.text
    return response.json()


def by_heading(body):
    return {column["heading"]: column for column in body["columns"]}


def choose(client, case, source, member, column, purpose):
    return client.post(f"/api/v1/cases/{case}/imports/{source}/column-purposes", json={
        "member_path": member, "header_row": column["header_row"], "column": column["column"], "purpose": purpose})


def ledger(client, case):
    """Everything a purpose must leave alone: rows, amounts, records and the analysis revision."""
    return {name: db.q_raw(f"select * from {name} where case_id=? order by all", [case])
            for name in ("flows", "flow_sources", "import_records", "import_sources", "analysis_state")} | {
        "stats": client.get(f"/api/v1/cases/{case}/stats").json()}


def test_headings_name_columns_whose_cells_fit(client, make_case):
    case = make_case()
    source, member = imported(client, case, csv_bytes())
    body = read(client, case, source, member)
    assert body["available"] is True
    assert {name: column["purpose"] for name, column in by_heading(body).items()} == {
        "IP地址": "ip", "MAC地址": "mac", "设备号": "device", "终端号": "terminal", "柜员号": "teller", "交易网点": "branch_name",
        "打印日期": "date", "自定义栏": None}
    unknown = by_heading(body)["自定义栏"]
    assert (unknown["basis"], unknown["conflict_row"]) == (None, None)


def test_one_contradicting_cell_leaves_the_column_unrecognised_and_names_its_row(client, make_case):
    case = make_case()
    rows = [list(row) for row in ROWS]
    rows[1][6] = "10.0.0.256"
    rows[2][7] = "00-1A-2B-3C-4D"
    source, member = imported(client, case, csv_bytes(rows))
    columns = by_heading(read(client, case, source, member))
    assert (columns["IP地址"]["purpose"], columns["IP地址"]["conflict_row"]) == (None, 3)
    assert (columns["MAC地址"]["purpose"], columns["MAC地址"]["conflict_row"]) == (None, 4)
    assert "ip" not in columns["IP地址"]["options"]
    refused = choose(client, case, source, member, columns["IP地址"], "ip")
    assert refused.status_code == 422 and "原第 3 行" in refused.json()["error"]["message"]


def test_a_choice_is_kept_undone_and_never_touches_the_ledger(client, make_case):
    case, other = make_case(), make_case("另一案")
    source, member = imported(client, case, csv_bytes())
    twin, _ = imported(client, other, csv_bytes())
    before = ledger(client, case)
    column = by_heading(read(client, case, source, member))["自定义栏"]
    assert choose(client, case, source, member, column, "note").status_code == 200
    kept = by_heading(read(client, case, source, member))["自定义栏"]
    assert (kept["purpose"], kept["basis"]) == ("note", "user")
    assert ledger(client, case) == before
    # The same file in another case is not described by this case's choice.
    assert by_heading(read(client, other, twin, member))["自定义栏"]["purpose"] is None
    assert client.get(f"/api/v1/cases/{other}/imports/{source}/column-purposes",
                      params={"member_path": member}).status_code == 404
    undone = choose(client, case, source, member, column, None)
    assert by_heading(undone.json())["自定义栏"]["purpose"] is None
    assert ledger(client, case) == before


def test_a_ledger_column_cannot_be_given_a_purpose(client, make_case):
    case = make_case()
    source, member = imported(client, case, csv_bytes())
    amount = {"header_row": 1, "column": HEADINGS.index("交易金额") + 1}
    refused = choose(client, case, source, member, amount, "note")
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "column_purpose_scope")


def test_the_original_cells_stay_readable_as_written(client, make_case):
    case = make_case()
    source, member = imported(client, case, csv_bytes())
    column = by_heading(read(client, case, source, member))["MAC地址"]
    choose(client, case, source, member, column, "device")
    page = client.get(f"/api/v1/cases/{case}/imports/{source}/review", params={"member_path": member}).json()
    assert [row["original"][column["column"] - 1]["value"] for row in page["items"]] == [row[7] for row in ROWS]


def test_withdrawal_stops_choices_and_the_same_file_keeps_them(client, make_case):
    case = make_case()
    source, member = imported(client, case, csv_bytes())
    column = by_heading(read(client, case, source, member))["自定义栏"]
    choose(client, case, source, member, column, "note")
    [batch] = db.q_raw("select batch_id from import_source_operations where source_id=?", [source])
    client.delete(f"/api/v1/cases/{case}/sources/{source}/operation",
                  params={"expected_batch_id": str(batch["batch_id"])}).raise_for_status()
    assert choose(client, case, source, member, column, "place").json()["error"]["code"] == "source_withdrawn"
    again, member = imported(client, case, csv_bytes())
    assert again != source
    assert by_heading(read(client, case, again, member))["自定义栏"]["purpose"] == "note"


def test_workbook_serial_dates_need_the_whole_column(client, make_case):
    def workbook(last):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "币种", "打印日期", "IP地址"])
        for number, serial in enumerate((45321, 45322, last), 1):
            sheet.append([f"2046-04-15 08:0{number}:00", "SYN-OWN-1", f"SYN-PEER-{number}", "出", "5.11", "CNY", serial, "10.0.0.1"])
        stream = io.BytesIO()
        book.save(stream)
        return stream.getvalue()
    case = make_case()
    for last, purpose, conflict in ((45323, "excel_date", None), (12, None, 4)):
        source, member = imported(client, case, workbook(last), f"synthetic-{last}.xlsx")
        columns = by_heading(read(client, case, source, member))
        assert (columns["打印日期"]["purpose"], columns["打印日期"]["conflict_row"]) == (purpose, conflict)
        assert columns["IP地址"]["purpose"] == "ip"


def test_a_missing_original_answers_unavailable(client, make_case):
    case = make_case()
    source, member = imported(client, case, csv_bytes())
    read(client, case, source, member)
    db.x("update import_sessions set source_state='missing' where import_id=?", [source])
    body = read(client, case, source, member)
    assert (body["available"], body["columns"]) == (False, [])


@pytest.mark.parametrize("heading,first", [
    ("IP地址", "ip"), ("登录IP", "ip"), ("ip_address", "ip"), ("IP归属地", "place"), ("MAC地址 [列7]", "mac"), ("Mac", "mac"),
    ("设备序列号", "device"), ("IMEI", "device"), ("终端IP", "ip"), ("终端编号", "terminal"), ("交易柜员号", "teller"),
    ("网点代码", "branch_code"), ("交易网点名称", "branch_name"), ("交易发生地", "place"), ("打印日期", "date"),
    ("入账时间", "datetime"), ("对方身份证号", "document_number"), ("交易对手余额", "counter_balance"),
    ("金额", None), ("合成标记", None), ("邮箱地址", "email"), ("联系地址", "address"),
])
def test_heading_grammar(heading, first):
    assert next(iter(purposes.nominated(heading)), None) == first


@pytest.mark.parametrize("name,good,bad", [
    ("ip", ["1.2.3.4", "1.2.3.4:8080", "::1", "1.2.3.4;5.6.7.8"], ["1.2.3", "1.2.3.4 某地", "1.2.3.4:70000", "12345", ";"]),
    ("mac", ["aa:bb:cc:dd:ee:ff", "AABBCCDDEEFF", "aabb.ccdd.eeff"], ["aa:bb-cc:dd:ee:ff", "aa:bb:cc:dd:ee", "gg:bb:cc:dd:ee:ff"]),
    ("date", ["2046-04-05", "2046年4月5日", "20460405", "13/04/2046"], ["2046-13-40", "20461399", "13/13/2046", "45321"]),
    ("datetime", ["2046-04-05 08:01", "2046-04-05T08:01:02.123Z", "20460405080102"], ["2046-04-05", "2046-04-05 25:00:00"]),
    ("time", ["08:01:02", "080102", "8时1分"], ["250102", "45321"]),
    ("phone", ["138 0000 0000", "010-00000000"], ["无号码"]),
])
def test_shapes(name, good, bad):
    assert [text for text in good if not purposes.SHAPES[name]("text", text)] == []
    assert [text for text in bad if purposes.SHAPES[name]("text", text)] == []


def test_contract_lists_every_purpose():
    from typing import get_args
    from app.api.models import ColumnPurposeName
    assert get_args(ColumnPurposeName) == purposes.PURPOSES
