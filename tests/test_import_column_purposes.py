"""Purposes of the columns outside the ledger: read from the heading, checked against every cell, chosen by the user."""
import datetime as dt
import io
import zipfile

import openpyxl
import pytest

from app import db
from app.services import import_column_purposes as purposes
from test_archive_auxiliary_rows import source as auxiliary_archive
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_table_structure_reading import LEDGER, ledger_rows, raw_lines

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


def sheet_bytes(rows):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


FLAT = ["交易日期", "付款方账号", "收款方账号", "交易金额", "币种"]


def flat(day, *rest):
    return [f"2026-01-{day:02d}", "SYN-A", "SYN-B", f"{day}.00", "CNY", *rest]


def where(body):
    return {(column["header_row"], column["heading"]): (column["purpose"], column["conflict_row"]) for column in body["columns"]}


def test_native_workbook_moments_and_formulas(client, make_case):
    case = make_case()
    source, member = imported(client, case, sheet_bytes([
        [*FLAT, "登录时间", "登录时刻", "IP地址"],
        flat(1, dt.datetime(2026, 1, 1, 9, 10, 11), dt.time(0, 0, 5), "10.0.0.1"),
        flat(2, dt.datetime(2026, 1, 2, 9, 10, 11), dt.time(9, 1, 2), '=CONCATENATE("10.0.0.","2")')]), "synthetic.xlsx")
    assert where(read(client, case, source, member)) == {
        (1, "登录时间"): ("excel_date", None), (1, "登录时刻"): ("time", None), (1, "IP地址"): (None, 3)}


def test_pages_of_one_table_are_one_and_another_heading_row_is_its_own(client, make_case):
    case = make_case()
    first, other = [*FLAT, "IP地址", "柜员号"], [*FLAT, "MAC地址", "交易网点"]
    source, member = imported(client, case, csv_bytes([
        flat(1, "10.0.0.1", "0001"), first, flat(2, "10.0.0.2", "0002"), first, flat(3, "bad", "0003"),
        other, flat(4, "00-1A-2B-3C-4D-5E", "合成支行")], first))
    assert where(read(client, case, source, member)) == {
        (1, "IP地址"): (None, 6), (1, "柜员号"): ("teller", None),
        (7, "MAC地址"): ("mac", None), (7, "交易网点"): ("branch_name", None)}


def test_a_page_note_of_the_same_account_is_no_data_row(client, make_case):
    case = make_case()
    head, blank = ["交易日期", "对方账号", "收付标志", "交易金额", "币种", "柜员号"], [""] * 5
    row = lambda day: [f"2026-01-{day:02d}", "SYN-B", "出", f"{day}.00", "CNY", f"000{day}"]
    source, member = imported(client, case, sheet_bytes([
        ["账号：6200000000000001", *blank], head, row(1), row(2),
        ["账号：6200000000000001", *blank[:4], "第2页"], head, row(3), row(4)]), "synthetic.xlsx")
    assert db.q_raw("select disposition from import_records where case_id=? and source_row=5", [case]) == [{"disposition": "auxiliary"}]
    assert where(read(client, case, source, member)) == {(2, "柜员号"): ("teller", None)}


def test_a_two_tier_region_after_a_flat_one_is_not_read_under_the_first_headings(client, make_case):
    # The receipt records no labels for the later region (header rows only).
    case = make_case()
    up = ["入账", "收款方", "付款方", "账面余额", "本笔发生额", "交易", "结算", "终端信息", "网点信息"]
    down = ["年月日", "账户标识", "账户标识", "元", "分", "年月日", "币种", "MAC地址", "网点名称"]
    source, member = imported(client, case, sheet_bytes([
        [*FLAT, None, None, "IP地址", "柜员号"], flat(1, None, None, "10.0.0.1", "0001"), [None] * 9, up, down,
        ["2026-01-20", "SYN-B", "SYN-A", "100", "301", "2026-01-07", "CNY", "00-1A-2B-3C-4D-5E", "合成支行"]]), "synthetic.xlsx")
    found = where(read(client, case, source, member))
    assert (found[1, "IP地址"], found[1, "柜员号"]) == (("ip", None), ("teller", None))
    assert (found[5, "MAC地址"], found[5, "网点名称"]) == (("mac", None), ("branch_name", None))


def test_a_line_joined_back_by_the_import_is_checked_in_its_joined_columns(client, make_case):
    case = make_case()
    rows = [[*row, f"00{number}", f"10.0.0.{number}"] for number, row in enumerate(ledger_rows(), 1)]
    rows[2][7] = "货款,首付"
    source, member = imported(client, case, raw_lines([*LEDGER, "柜员号", "IP地址"], *rows))
    assert db.q_raw("select count(*) n from flows where case_id=?", [case])[0]["n"] == 6
    assert where(read(client, case, source, member)) == {(1, "柜员号"): ("teller", None), (1, "IP地址"): ("ip", None)}


def test_a_line_of_another_width_is_no_evidence_against_a_column(client, make_case):
    case = make_case()
    rows = [list(row) for row in ROWS]
    rows[1].insert(3, "SYN-extra")
    source, member = imported(client, case, csv_bytes(rows))
    assert db.q_raw("select reason_code from import_records where case_id=? and source_row=3", [case]) == [{"reason_code": "row_width"}]
    assert by_heading(read(client, case, source, member))["IP地址"]["purpose"] == "ip"


def test_members_of_one_archive_are_read_apart(client, make_case):
    case = make_case()
    bad = [list(row) for row in ROWS]
    bad[0][6] = "bad"
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("a.csv", csv_bytes())
        archive.writestr("b.csv", csv_bytes([[cell.replace("SYN-OWN-1", "SYN-OWN-2") for cell in row] for row in bad]))
    source, _ = imported(client, case, stream.getvalue(), "synthetic.zip")
    members = {row["member_path"]: by_heading(read(client, case, source, row["member_path"]))["IP地址"] for row in db.q_raw(
        "select member_path from import_members where source_id=? order by member_path", [source])}
    assert [(column["purpose"], column["conflict_row"]) for column in members.values()] == [("ip", None), (None, 2)]


def test_auxiliary_members_without_listed_columns_answer_unavailable(client, make_case):
    case = make_case()
    source, _ = imported(client, case, auxiliary_archive(), "synthetic.zip")
    members = [row["member_path"] for row in db.q_raw(
        "select member_path from import_members where source_id=? and role='auxiliary'", [source])]
    assert members and not any(read(client, case, source, member)["available"] for member in members)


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
    ("交易柜员", "teller"), ("终端", "terminal"), ("设备", "device"),
    ("记账日", "date"), ("开户行名称", "branch_name"), ("IP地址（登录）", "ip"), ("网点地址", "address"),
    ("POS终端号", "terminal"), ("APP登录IP", "ip"), ("VIP", None), ("是否vip", None), ("zip", None), ("update", None), ("Login IP", "ip"), ("金额", None), ("合成标记", None), ("邮箱地址", "email"), ("联系地址", "address"),
])
def test_heading_grammar(heading, first):
    assert next(iter(purposes.nominated(heading)), None) == first


@pytest.mark.parametrize("name,good,bad", [
    ("ip", ["1.2.3.4", "1.2.3.4:8080", "::1", "1.2.3.4;5.6.7.8", "010.001.002.003"], ["1.2.3", "1.2.3.4 某地", "1.2.3.4:70000", "12345", ";"]),
    ("mac", ["aa:bb:cc:dd:ee:ff", "AABBCCDDEEFF", "aabb.ccdd.eeff", "aa bb cc dd ee ff"], ["aa:bb-cc:dd:ee:ff", "aa:bb:cc:dd:ee", "gg:bb:cc:dd:ee:ff"]),
    ("date", ["2046-04-05", "2046年4月5日", "20460405", "13/04/2046"], ["2046-13-40", "20461399", "13/13/2046", "45321"]),
    ("datetime", ["2046-04-05 08:01", "2046-04-05T08:01:02.123Z", "20460405080102", "204604050801", "2046-04-05-08.01.02.123456", "2046/4/5 8:1:2"], ["2046-04-05", "2046-04-05 25:00:00"]),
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
