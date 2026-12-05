"""Follow-ups of the reread hotfix (F74): every original is re-read as its import read it.

Synthetic tables only; expected values are counted by hand: the 31-column
feedback rows are 100.00 in and 20.00 out (120.00), the ledger six rows
of 10-60 (210.00), the two exports three payments (60.06).
"""
import io
import json
import zipfile

import pytest

from test_overlap_reading_context import ROWS, export
from test_table_structure_reading import LEDGER, committed, feedback_table, ledger_rows, preview, raw_lines, records

COLS31 = ("交易卡号 交易账号 交易方户名 交易方证件号码 交易时间 交易金额 交易余额 收付标志 交易对手账卡号 现金标志 对手户名 "
          "对手身份证号 对手开户银行 摘要说明 交易币种 交易网点名称 交易发生地 交易是否成功 传票号 IP地址 MAC地址 对手交易余额 "
          "交易流水号 日志号 凭证种类 凭证号 交易柜员号 备注 商户名称 交易类型 查询反馈结果原因").split()


def send(client, case, carrier, files):
    base = f"/api/v1/cases/{case}/imports"
    if carrier == "directory":
        response = client.post(base + "/directory/preview", files=[("files", item) for item in files])
    elif carrier == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as target:
            for name, data in files:
                target.writestr(name, data)
        response = client.post(base + "/preview", files={"file": ("pack.zip", stream.getvalue())})
    else:
        [item] = files
        response = client.post(base + "/preview", files={"file": item})
    assert response.status_code == 200, response.text[:300]
    view = response.json()
    committed(client, case, view)
    return records(client, case, view)


def money(client, case):
    stats = client.get(f"/api/v1/cases/{case}/stats").json()
    return stats["flows"], stats["amount_totals"]


def trailing(payload):
    return b"".join(line + (b",\n" if number else b"\n") for number, line in enumerate(payload.splitlines()))


@pytest.mark.parametrize("layout", ["footer", "trailing"])
@pytest.mark.parametrize("second", ["alone", "zip"])
def test_a_table_selected_into_a_dedicated_family_is_reread_as_decoded(client, database, make_case, layout, second):
    # Alone, the 31-column table with a footer or trailing commas is decoded leniently and selected into
    # its dedicated profile; a later copy of the same rows meets it as duplicates, never as unreadable.
    plain = feedback_table(COLS31, False)
    first = feedback_table(COLS31, True) if layout == "footer" else trailing(plain)
    case = make_case(f"{layout} {second}")
    send(client, case, "alone", [("a.csv", first)])
    [source] = database.q("select readings_json from import_sources where case_id=?", [case])
    # Its rows were not read by the structure reading: it records only how it was decoded.
    assert json.loads(source["readings_json"]) == {"table_decoding": "funds-trace-table-v69"}
    again = send(client, case, second, [("b.csv", plain)])
    assert money(client, case) == (2, [{"currency": "CNY", "amount": "120.00"}])
    assert {(record["disposition"], record["reason_code"]) for record in again} == {("duplicate", "transaction_valid")}


@pytest.mark.parametrize("first,second", [("zip", "zip"), ("zip", "alone"), ("alone", "zip")])
def test_a_joined_back_line_is_joined_back_on_reread(client, make_case, first, second):
    # A summary split by a bare comma is joined back on import (F23); a clean copy of the ledger meets every row.
    rows = ledger_rows()
    bad, good = list(rows), list(rows)
    bad[2] = ",".join(rows[2][:7]) + ",货款,首付"
    good[2] = ",".join(rows[2][:7]) + ',"货款,首付"'
    case = make_case(first + second)
    send(client, case, first, [("l.csv", raw_lines(LEDGER, *bad))])
    again = send(client, case, second, [("m.csv", raw_lines(LEDGER, *good))])
    assert money(client, case) == (6, [{"currency": "CNY", "amount": "210.00"}])
    assert {record["disposition"] for record in again} == {"duplicate"}, [r["reason_code"] for r in again]


@pytest.mark.parametrize("carrier", ["directory", "zip"])
def test_one_upload_of_two_overlapping_exports_reads_like_two_uploads(client, make_case, carrier):
    # The earlier member stands (3 flows, 60.06); the later one's copies are judged as a later upload's are.
    a, b = ("a.csv", export(ROWS[:3])), ("b.csv", export(ROWS[:3], extra="交易说明"))
    together, apart = make_case("together"), make_case("apart")
    send(client, together, carrier, [a, b])
    send(client, apart, carrier, [a])
    send(client, apart, carrier, [b])
    outcome = lambda case: (money(client, case),
                            client.get(f"/api/v1/cases/{case}/stats").json()["import_coverage"]["unresolved_records"])
    assert outcome(together) == outcome(apart) == ((3, [{"currency": "CNY", "amount": "60.06"}]), 3)


def test_a_standalone_original_that_no_longer_decodes_names_the_hold(client, database, make_case, monkeypatch):
    from app.services import import_posting_overlap
    case = make_case()
    send(client, case, "alone", [("a.csv", export(ROWS[:3], numbered=False))])
    registered = database.q("select source_id from import_sources where case_id=?", [case])[0]["source_id"]
    real, original_rows, current = import_posting_overlap._decode_table, import_posting_overlap._original_rows, {}

    def broken(raw, suffix, profile, readings):
        if current.get("registered"):
            raise import_posting_overlap.table.TableImportError("synthetic decode failure")
        return real(raw, suffix, profile, readings)

    def tracking(session, *args, **kwargs):
        current["registered"] = session.get("import_id") == registered
        try:
            return original_rows(session, *args, **kwargs)
        finally:
            current["registered"] = False

    monkeypatch.setattr(import_posting_overlap, "_decode_table", broken)
    monkeypatch.setattr(import_posting_overlap, "_original_rows", tracking)
    again = send(client, case, "alone", [("b.csv", export(ROWS[:3], extra="备注", numbered=False))])
    held = [record for record in again if record["disposition"] == "unresolved"]
    assert held and {record["reason_code"] for record in held} == {import_posting_overlap.UNREADABLE_REASON}
    assert money(client, case) == (3, [{"currency": "CNY", "amount": "60.06"}])
