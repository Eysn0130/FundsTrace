"""A remark governs a table region's units only when it is phrased as a unit declaration.

Ruling R1 (2026-12-10): ordinary remarks that merely contain a measure word
followed later by 以/按 (账户余额不足以扣款), or that name this row together
with a quantity (本行ATM存款2万元), no longer withhold every row of the region.
A remark that is not a declaration but does assign a scale (此笔按万元列示)
withholds its own row only. Counterexamples kept: a declaration phrased as
one (金额单位：万元, 以下金额以分计, 单位：元, 本表金额以万元列示), in a remark,
above the header or as a scaled heading, still governs the whole region
exactly as before; no amount is ever read at another magnitude.
"""
import io
import zipfile

import pytest

from app import case_packages, table_import
from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEADER = "交易时间,本方账号,对方账号,收付标志,交易金额,交易币种,备注"
AMOUNTS = ["1.03", "2.03", "3.03", "4.03"]


def payload(notes, cover=None, header=HEADER):
    rows = [f"2026-07-0{i + 1} 10:00:00,SYN-0001,0000-SYN-PEER,{'入' if i % 2 else '出'},{AMOUNTS[i]},CNY,{note}"
            for i, note in enumerate(notes)]
    return ("\n".join(([cover] if cover else []) + [header, *rows, ""])).encode()


def read(raw, profile=None):
    options = {"profile": profile} if profile else {}
    plan = table_import.parse(raw, suffix=".csv", **options)
    postings = [record for record in plan["records"] if record["reason_code"] != "preamble"]
    return ([str(row["amount"]) for row in plan["rows"]],
            [(record["source_row"], record["reason_code"]) for record in postings])


PROFILES = [None, table_import.VOUCHER_REFERENCE_PROFILE]
NARRATIVES = ["账户余额不足以扣款", "可用余额以银行系统记录为准", "余额不足，以实际扣款为准",
              "冲正后余额以次日对账单为准", "账户余额已不足以支付本次手续费"]


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", NARRATIVES)
def test_every_remark_a_balance_narrative_keeps_every_row(note, profile):
    amounts, records = read(payload([note] * 4), profile)
    assert amounts == AMOUNTS
    assert [reason for _row, reason in records] == ["transaction_valid"] * 4


@pytest.mark.parametrize("profile", PROFILES)
def test_row_naming_remarks_with_a_quantity_never_withhold_the_region(profile):
    notes = ["本行ATM存款2万元", "", "本行代发工资3笔共计5千元", ""]
    amounts, records = read(payload(notes), profile)
    assert amounts == AMOUNTS
    assert [reason for _row, reason in records] == ["transaction_valid"] * 4


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", ["此笔按万元列示", "退款金额按万元列示", "余额以千元为准"])
def test_a_remark_assigning_a_scale_without_a_declaration_withholds_only_its_row(note, profile):
    amounts, records = read(payload(["", note, "", ""]), profile)
    assert amounts == ["1.03", "3.03", "4.03"]
    assert records == [(2, "transaction_valid"), (3, "unknown_unit"), (4, "transaction_valid"),
                       (5, "transaction_valid")]


# Counterexamples: what the reading did before R1, unchanged.
@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", ["金额单位：万元", "以下金额以分计", "单位：元", "单位(分)", "本表以分计",
                                  "交易成功，金额单位：万元", "注：以下金额以分计", "本表金额已乘100", "面额"])
def test_a_declaration_in_a_remark_still_withholds_the_whole_region(note, profile):
    amounts, records = read(payload(["", "", note, ""]), profile)
    assert amounts == []
    assert [reason for _row, reason in records] == ["unknown_unit"] * 4


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", ["本表金额以万元列示", "本表金额单位为万元"])
def test_a_scoped_declaration_in_a_remark_still_scales_every_row(note, profile):
    amounts, records = read(payload([note, "", "", ""]), profile)
    assert amounts == ["10300.00", "20300.00", "30300.00", "40300.00"]
    assert [reason for _row, reason in records] == ["transaction_valid"] * 4


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("cover", ["金额单位：万元", "以下金额以分计"])
def test_a_declaration_above_the_header_still_withholds_rows_with_narratives(cover, profile):
    amounts, records = read(payload([NARRATIVES[0]] * 4, cover=cover), profile)
    assert amounts == []
    assert [reason for _row, reason in records] == ["unknown_unit"] * 4


def test_a_scaled_heading_still_scales_rows_with_narratives():
    raw = payload([NARRATIVES[0]] * 4, header=HEADER.replace("交易金额", "交易金额(万元)"))
    amounts, records = read(raw)
    assert amounts == ["10300.00", "20300.00", "30300.00", "40300.00"]
    assert [reason for _row, reason in records] == ["transaction_valid"] * 4


def _carried(client, make_case, raw):
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr("synthetic.csv", raw)
    results, cases = {}, {}
    for carrier in ("alone", "zip", "directory"):
        case = make_case(f"R1 {carrier}")
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            response = client.post(base + "/directory/preview", files=[("files", ("synthetic.csv", raw))])
            assert response.status_code == 200, response.text
            view = response.json()
        else:
            view = preview(client, case, raw if carrier == "alone" else zipped.getvalue(),
                           "synthetic.csv" if carrier == "alone" else "synthetic.zip")
        job = complete(client, case, view)
        assert job["stage"] == "done", (carrier, job)
        records = client.get(base + f"/{view['import_id']}/records").json()["items"]
        flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
        results[carrier] = (sorted((r["source_row"], r["reason_code"]) for r in records),
                            sorted(row["amount"] for row in flows))
        cases[carrier] = case
    return results, cases


@pytest.mark.parametrize("notes,expected", [
    ([NARRATIVES[0]] * 4, AMOUNTS),
    (["本行ATM存款2万元", "", "此笔按万元列示", ""], ["1.03", "2.03", "4.03"]),
    (["", "", "金额单位：万元", ""], []),
])
def test_single_file_zip_directory_and_case_package_agree(client, database, make_case, notes, expected):
    results, cases = _carried(client, make_case, payload(notes))
    assert results["alone"][1] == expected, results
    assert all(result == results["alone"] for result in results.values()), results
    query = "select trade_time,amount,currency from flows where case_id=? order by trade_time"
    for case in cases.values():
        restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
        assert database.q_raw(query, [restored]) == database.q_raw(query, [case])
