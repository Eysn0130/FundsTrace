"""A cue in a record row reaches its whole region unless it is shown to be less (R1, unit-statement-reading-v1).

Ruling R1 (2026-12-10): ordinary remarks that merely contain a measure word
followed later by 以/按 (账户余额不足以扣款), or that name this row together
with a quantity (本行ATM存款2万元), no longer withhold every row of the region.
A remark naming only its own record with a unit (此笔按万元列示) withholds its
own row. Counterexamples kept (review of 0b5030c, B1): every other wording of
a unit declaration, in a remark, a summary, another column or a footer line
with a label cell, reads exactly as the former reading read it; no amount is
read at another magnitude.
"""
import io
import json
import zipfile

from openpyxl import Workbook
import pytest

from app import case_packages, table_import, table_movement_units, unit_statement_reading
from test_automatic_table_import import preview
from test_feedback_import_api import complete

HEADER = ["交易时间", "本方账号", "对方账号", "对方户名", "收付标志", "交易金额", "交易币种", "摘要", "备注"]
NOTE, SUMMARY, NAME = 8, 7, 3
AMOUNTS = ["1.03", "2.03", "3.03", "4.03"]


def records(notes, column=NOTE):
    rows = []
    for i, note in enumerate(notes):
        row = [f"2026-07-0{i + 1} 10:00:00", "SYN-0001", "0000-SYN-PEER", "合成乙", "入" if i % 2 else "出",
               AMOUNTS[i], "CNY", "", ""]
        if note:
            row[column] = note
        rows.append(row)
    return rows


def _quote(value):
    return f'"{value}"' if "," in value else value


def csv_bytes(rows, cover=None):
    lines = ([cover] if cover else []) + [",".join(HEADER)] + [",".join(_quote(cell) for cell in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def read(raw, profile=None, suffix=".csv", reading=None, start=2):
    """(booked amounts, [(row, reason)] of the four transaction rows) under the current or a given reading."""
    options = {"profile": profile} if profile else {}
    plan = table_import.parse(raw, suffix=suffix, _unit_statement=reading, **options)
    return ([str(row["amount"]) for row in plan["rows"]],
            [(record["source_row"], record["reason_code"]) for record in plan["records"]
             if start <= record["source_row"] < start + 4])


PROFILES = [None, table_import.VOUCHER_REFERENCE_PROFILE]
NARRATIVES = ["账户余额不足以扣款", "可用余额以银行系统记录为准", "余额不足，以实际扣款为准",
              "冲正后余额以次日对账单为准", "账户余额已不足以支付本次手续费"]


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", NARRATIVES)
def test_every_remark_a_balance_narrative_keeps_every_row(note, profile):
    raw = csv_bytes(records([note] * 4))
    amounts, held = read(raw, profile)
    assert amounts == AMOUNTS and [reason for _row, reason in held] == ["transaction_valid"] * 4
    # The former reading withheld the region: what the reading gate compares.
    assert read(raw, profile, reading=False)[0] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_row_naming_remarks_with_a_quantity_never_withhold_the_region(profile):
    """Every unit word counts a quantity the remark mentions, and nothing assigns a measure."""
    notes = ["本行ATM存款2万元", "本笔是元旦促销款", "本行代发工资3笔共计5千元", "扣除手续费5元"]
    amounts, held = read(csv_bytes(records(notes)), profile)
    assert amounts == AMOUNTS and [reason for _row, reason in held] == ["transaction_valid"] * 4


# The narrow release (final review of 5403cc9): kept by the real-case replays.
RELEASED = ["账户余额不足以扣款", "可用余额以银行系统记录为准", "本行人民币活期转账", "合同款人民币转入",
            "可追溯计量的业务", "本行ATM存款2万元", "本笔是元旦促销款", "分期付款", "本行分行转入", "活期计息入账",
            "同城人民币跨行转账", "本行同名账户人民币转入", "按规定计价", "已列示于对账单",
            "2026-07-01 10:00:00到账，余额以实际为准",
            # Real-case review of 95ce8dd: 其他 in a narrative; letters of a merchant name or code.
            "转账给其他账户", "其他费用退回", "支付宝ABCDEFGH订单", "扫码XY付款"]


@pytest.mark.parametrize("place", ["remark", "summary", "other"])
@pytest.mark.parametrize("note", RELEASED)
def test_an_ordinary_remark_states_no_unit(note, place):
    """人民币 is the default currency; 合同, 同城, 计息, 元旦, 分期 and 分行 are plain words."""
    column = {"remark": NOTE, "summary": SUMMARY, "other": NAME}[place]
    amounts, held = read(csv_bytes(records([note] * 4, column)))
    assert amounts == AMOUNTS and [reason for _row, reason in held] == ["transaction_valid"] * 4


# Review of 0b5030c (B1): wordings that must keep the region's rule.
DECLARATIONS = [
    "单位:万", "金额单位：万", "单位：百万", "单位:千", "单位：千美元", "单位:万美元", "单位:10000元", "单位：1万元",
    "单位：“万元”", "金额以千位计", "金额需除以100", "amount in cents", "amounts in cents", "Amount unit: cent",
    "金额单位:人民币(万元)", "单位：万元（人民币）", "单位：万元人民币", "单位：RMB万元", "金额单位：万元（下同）",
    "金额单位：万元（含税）", "金额单位：分（人民币）", "金额（单位：万元）", "【单位：万元】", "〔单位：万元〕",
    "*单位：万元", "※单位：万元", "币种：美元 单位：万元", "单位：万元 币种：人民币", "货币单位：万元",
    "本表所列金额单位为万元", "本表所有金额均以万元为单位", "本报表金额单位为万元", "本对账单金额单位为万元",
    "本明细金额单位：万元", "账户金额单位：万元", "流水金额单位：万元", "单位均为万元", "单位统一为万元",
    "以下单位均为万元", "以万元为单位填列", "特别说明：金额单位为万元", "温馨提示：金额单位为万元",
    "请注意：金额单位为万元", "注意：以下金额以分计", "金额以分计 请核对", "金额除以100为元", "单位-万元",
    "单位—万元",
    # Quick review of 18acdca (high 1): other scale spellings.
    "单位：仟元", "金额单位：仟元", "单位：萬元", "单位：一万元", "单位：壹万元", "单位：k", "单位：W", "单位：10K",
    "金额以w为单位", "金额以K计", "金额以万欧计", "万元为单位", "金额均万元为单位",
    # (high 2): 本行 is also "our bank"; words reaching beyond one record.
    "注：本行流水金额均以分计", "以下金额以分计（本行系统导出）", "说明：本行导出数据金额已乘100",
    "本行提示：本表金额均以万元计", "该行金额及以下各行均以万元计",
    # Review of 8113721: assignments outside any closed wording, and scopes beyond one record.
    "金额按照万元计", "金额按照万元列示", "金额依万元列示", "金额照万元计", "金额按10000元计", "金额以10000元计",
    "金额单位见下：万元", "数额以萬計", "金额以分币计", "金额统一折万元后按此列示", "自本笔起金额按万元计",
    "此笔及之后金额以万元计", "本笔开始按分计", "本行按万元计，后续同", "单位换算：1万元=10000元",
    # Review of c2a9d4b: a quantity right after 以/按 with an amount subject is the counting unit;
    # a scope word or a ratio never releases.
    "金额按10000元", "金额以1万元", "金额以一万元", "金额以人民币2万元", "本表金额均按1000元", "金额以1万元为一档",
    "数额按2万元一个数", "金额已按1:10000缩小",
    # Real-case replay of c2a9d4b: a currency counted in, 下同, a counting 计.
    "以人民币万元为单位", "金额以人民币计", "单位：人民币元", "以下同：单位万元", "本笔起按万元计",
    # Real-case review of 0d16a3e: counting words with a unit word.
    "金额以万元计", "以人民币计价", "按千元列示", "以分为单位", "换算为万元",
    # Last quick review of e173577: a currency named generically; 后同.
    "金额按原币列示", "金额以原币计", "金额按外币列示", "金额以本位币计", "本笔按万元计，后同",
    # Integration review of 1c7895b: a one-character unit or scale is one wherever it stands.
    "金额以元表示", "金额以元记载", "金额按元取整", "金额以分填列", "金额以分折算", "金额以万填列", "金额以千折算",
    "金额以分入账", "金额以元显示", "金额以元入账", "金额以分换算", "金额以分核算", "金额以分结算", "金额以分显示",
    "金额以千元填列", "金额用分记账", "金额以本币计", "以折算币计", "金额以圆计", "金额以块计",
    # Final review of 5403cc9 (B1): a currency other than the default, named or generic, read as CNY.
    "港币", "美元账户", "外币汇款", "本币转账", "折算币种转入", "USD", "泰铢转入", "金额折合港元", "币种为人民币",
    "本表币种：港币", "交易金额以USDT结算", "韩元入账",
    # (B2) a bare number that scales.
    "金额以10000计", "每1元代表100元", "金额等于10000元", "按10000折合", "余额以2万元为限", "手续费按2元收取",
    "本笔金额为5万元", "金额以K计",
    # (B3) a statement of the table that also names this row.
    "本笔金额以万元计", "本笔及其余各笔金额以万元计", "本行金额以万元列示", "此笔按万元列示", "这笔余额以万元为准",
    "本笔与本表金额以分计",
    # Real-case review of 95ce8dd: 其他/其余 reaching other rows; letters counted in.
    "其他各笔按万元计", "其余同", "以USDT结算", "金额以ETH计", "本表币种:HKD", "金额以【USD】计", "金额以 U S D 计",
    # Review of c00dfb3: a currency outside any list, a bare number, marks around the object.
    "金额以卢比结算", "金额以卢比计", "金额按里拉计价", "金额以迪拉姆列示", "金额以克朗计", "金额以林吉特计价",
    "金额以雷亚尔计", "金额以第纳尔计", "金额以兹罗提计", "金额以谢克尔计", "金额以円计", "金额以日円列示",
    "金额以美刀计", "金额按美刀",
    "金额以10000核算", "金额按100入账", "金额以0.01显示", "金额按10000登记", "金额以1000列报", "金额按1/100记账",
    "金额按100取整", "金额以10000为基数", "金额以10000", "金额按100",
    "金额以（1万）入账", "金额以(1万元)显示", "金额以（壹万元）标示", "金额以「1万」入账", "金额按[1000元]登记",
    "金额以“1万元”为准", "金额以「USDT」计", "金额以『BTC』计价", "金额以｢USDT｣计", "金额以{USDT}计", "金额以·USDT·计",
    "金额以 人民币计", "金额按 人民币列示", "金额以「人民币」计", "金额以 RMB 计", "金额以atm计",
    # Declarations the first R1 build already kept.
    "金额单位：万元", "以下金额以分计", "单位：元", "单位(分)", "本表以分计", "交易成功，金额单位：万元",
    "注：以下金额以分计", "本表金额已乘100", "面额", "退款金额按万元列示", "余额以千元为准"]


@pytest.mark.parametrize("place", ["remark", "summary", "other", "footer"])
@pytest.mark.parametrize("statement", DECLARATIONS)
def test_every_declaration_wording_keeps_the_region(statement, place):
    """No declaration wording passes the narrow release, and every one reads exactly as the former
    reading read it: the region where its cue reached the region, a row-scoped statement (本笔金额以万元计)
    for its row, and a wording no cue finds (港币, 换算为万元) as before."""
    column = {"remark": NOTE, "summary": SUMMARY, "other": NAME, "footer": NOTE}[place]
    rows = records([""] * 4) if place == "footer" else records(["", "", statement, ""], column)
    if place == "footer":
        # A label cell and a statement cell after the records: no transaction of its own.
        rows.append(["注", "", "", "", "", "", "", "", statement])
    raw = csv_bytes(rows)
    current, former = read(raw), read(raw, reading=False)
    assert table_movement_units.record_scope(statement) == "region"
    assert current == former
    if place in ("remark", "footer") and former[0] == []:
        assert {reason for _row, reason in current[1]} == {"unknown_unit"}, current


@pytest.mark.parametrize("note,amounts", [
    ("本行金额以万元列示", ["1.03", "2.03", "30300.00", "4.03"]),
    ("本笔金额以万元计", None), ("本笔金额以美分计", None), ("本行金额以分计", None)])
def test_a_row_scoped_statement_reads_as_on_main(note, amounts):
    """The former reading scopes these to their row: R1 leaves them alone."""
    raw = csv_bytes(records(["", "", note, ""]))
    current = read(raw)
    assert current == read(raw, reading=False)
    if amounts:
        assert current[0] == amounts
    else:
        assert dict(current[1])[2] == dict(current[1])[3] == dict(current[1])[5] == "transaction_valid"


@pytest.mark.parametrize("note", ["金额以美刀计", "金额以10000核算", "金额以「USDT」计"])
def test_a_scale_or_currency_remark_conflicts_with_a_heading_in_ten_thousands_and_a_usd_column(note):
    raw = (csv_bytes(records(["", note, "", ""])).replace("交易金额".encode(), "交易金额(万元)".encode(), 1)
           .replace(",CNY,".encode(), ",USD,".encode()))
    amounts, held = read(raw)
    assert amounts == [] and {reason for _row, reason in held} <= {"unknown_unit", "conflicting_unit"}, held


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", ["本表金额以万元列示", "本表金额单位为万元"])
def test_a_scoped_declaration_in_a_remark_still_scales_every_row(note, profile):
    amounts, held = read(csv_bytes(records([note, "", "", ""])), profile)
    assert amounts == ["10300.00", "20300.00", "30300.00", "40300.00"]
    assert [reason for _row, reason in held] == ["transaction_valid"] * 4


@pytest.mark.parametrize("cover", ["金额单位：万元", "以下金额以分计"])
def test_a_declaration_above_the_header_still_withholds_rows_with_narratives(cover):
    amounts, held = read(csv_bytes(records([NARRATIVES[0]] * 4), cover=cover), start=3)
    assert amounts == [] and {reason for _row, reason in held} == {"unknown_unit"}


def test_a_remark_counting_in_yuan_conflicts_with_a_heading_in_ten_thousands():
    """交易金额(万元) with 金额以元表示: the two scales conflict; 1.03 is never booked as 10300.00."""
    raw = csv_bytes(records(["金额以元表示", "", "", ""])).replace("交易金额".encode(), "交易金额(万元)".encode(), 1)
    amounts, held = read(raw)
    assert amounts == [] and {reason for _row, reason in held} <= {"unknown_unit", "conflicting_unit"}, held


def test_a_scaled_heading_still_scales_rows_with_narratives():
    raw = csv_bytes(records([NARRATIVES[0]] * 4)).replace("交易金额".encode(), "交易金额(万元)".encode(), 1)
    assert read(raw)[0] == ["10300.00", "20300.00", "30300.00", "40300.00"]


def _workbook(rows):
    book = Workbook()
    book.active.append(HEADER)
    for row in rows:
        book.active.append([*row[:5], float(row[5]), *row[6:]])
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def test_a_workbook_reads_alike():
    assert read(_workbook(records([NARRATIVES[1]] * 4)), suffix=".xlsx")[0] == AMOUNTS
    amounts, held = read(_workbook(records(["", "金额单位：万元（下同）", "", ""])), suffix=".xlsx")
    assert amounts == [] and {reason for _row, reason in held} == {"unknown_unit"}


def test_letters_other_than_the_closed_list_keep_the_region():
    assert table_movement_units.record_scope("交易金额以USDT结算") == "region"
    assert table_movement_units.record_scope("交易金额以USD结算") == "region"
    assert table_movement_units.record_scope("本行ATM存款2万元") == "none"
    assert table_movement_units.record_scope("支付宝ABCDEFGH订单") == "none"
    assert table_movement_units.record_scope("金额以 U S D 计") == "region"


def test_a_foreign_currency_remark_conflicts_with_a_heading_in_ten_thousands():
    raw = csv_bytes(records(["本表币种：港币", "", "", ""])).replace("交易金额".encode(), "交易金额(万元)".encode(), 1)
    amounts, held = read(raw)
    assert amounts == [] and {reason for _row, reason in held} <= {"unknown_unit", "conflicting_unit"}, held


def test_a_labelled_date_is_no_record_row():
    """制表日期：… in the time column does not make a footer line a record row."""
    rows = records([""] * 4)
    rows.append(["制表日期：2026-07-09", "", "", "", "", "", "", "", "本表金额以万元计"])
    amounts, held = read(csv_bytes(rows))
    assert read(csv_bytes(rows), reading=False) == (amounts, held)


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
        assert job["result"]["readings"][unit_statement_reading.RECEIPT_KEY] == unit_statement_reading.POLICY, job
        found = client.get(base + f"/{view['import_id']}/records").json()["items"]
        flows = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
        results[carrier] = (sorted((r["source_row"], r["reason_code"]) for r in found),
                            sorted(row["amount"] for row in flows))
        cases[carrier] = case
    return results, cases


@pytest.mark.parametrize("notes,expected", [
    ([NARRATIVES[0]] * 4, AMOUNTS),
    (["本行ATM存款2万元", "", "此笔按万元列示", ""], []),
    (["", "", "金额单位：万元（下同）", ""], []),
])
def test_single_file_zip_directory_and_case_package_agree(client, database, make_case, notes, expected):
    results, cases = _carried(client, make_case, csv_bytes(records(notes)))
    assert results["alone"][1] == expected, results
    assert all(result == results["alone"] for result in results.values()), results
    query = "select trade_time,amount,currency from flows where case_id=? order by trade_time"
    for case in cases.values():
        restored = case_packages.import_package(case_packages.export_package(case)[0])["case_id"]
        assert database.q_raw(query, [restored]) == database.q_raw(query, [case])


def _former(database, view, *names):
    """The ready session as a build before these readings saved it."""
    stored = json.loads(database.q("select request_json from import_sessions where import_id=?",
                                   [view["import_id"]])[0]["request_json"])
    for name in names or (unit_statement_reading.RECEIPT_KEY,):
        assert name in stored["_readings"], name
        stored["_readings"].pop(name)
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(stored), view["import_id"]])


def test_a_ready_session_from_before_the_reading_needs_a_new_preview(client, database, make_case):
    """Its preview withheld every row; committing now would book rows it never showed."""
    cid = make_case("Synthetic former unit statement session")
    raw = csv_bytes(records([NARRATIVES[0]] * 4))
    view = preview(client, cid, raw)
    _former(database, view)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", unit_statement_reading.REPREVIEW, True), job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
    view = preview(client, cid, raw)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 4, job
    [source] = database.q("select readings_json from import_sources where case_id=? and source_id=?",
                          [cid, view["import_id"]])
    assert json.loads(source["readings_json"])[unit_statement_reading.RECEIPT_KEY] == unit_statement_reading.POLICY
    restored = case_packages.import_package(case_packages.export_package(cid)[0])["case_id"]
    assert client.get(f"/api/v1/cases/{restored}/flows").json()["total"] == 4


def test_a_former_session_the_reading_leaves_alike_commits(client, database, make_case):
    cid = make_case("Synthetic former unit statement session, unchanged rows")
    view = preview(client, cid, csv_bytes(records(["", "", "金额单位：万元（下同）", ""])))
    _former(database, view)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job


@pytest.mark.parametrize("recorded,conflicts", [({}, [3]), ({"unit_statement": "unit-statement-reading-v1"}, [])])
def test_zero_scale_review_reads_a_committed_original_as_its_source_did(monkeypatch, recorded, conflicts):
    """trace_review rechecks a committed original's zero rows by the unit reading its source records:
    a source committed before R1 keeps the former reading (the remark withheld the region)."""
    import contextlib
    from app import db, import_originals
    from app.services import trace_review

    physical = [HEADER, *records([NARRATIVES[0], "", ""])]
    physical[2][5] = "0.00"

    @contextlib.contextmanager
    def originals(*_args):
        yield iter(physical)

    monkeypatch.setattr(import_originals, "csv_original_records", originals)
    monkeypatch.setattr(db, "q_raw", lambda sql, params: [{"readings_json": json.dumps(recorded)}])
    locator = {"encoding": "utf-8", "parser_version": table_import.VOUCHER_REFERENCE_PROFILE, "source_id": "SYN-SRC"}
    zeros = {3: physical[2]}
    comparisons = {2: physical[1], 4: physical[3]}
    assert trace_review._bank_csv_zero_scale_conflicts(io.BytesIO(), locator, {}, zeros, comparisons, 7) == conflicts


def _ledger(balances, notes):
    header = "交易时间,本方账号,对方账号,对方户名,收付标志,交易金额,余额,币种,备注\n"
    rows = [("2026-04-01 09:00:00", "收", "100.00"), ("2026-04-01 09:10:00", "收", "80.00")]
    return (header + "".join(f'{stamp},SYN-0001,0000-SYN-PEER,合成乙,{direction},{amount},"{balance}",CNY,{note}\n'
                             for (stamp, direction, amount), balance, note in zip(rows, balances, notes))).encode()


@pytest.mark.parametrize("balances,code", [
    # Only the unit reading reads these rows otherwise: its own code.
    (["1,100.00", "1,180.00"], unit_statement_reading.REPREVIEW),
    # An unreadable balance the former balance reading also held: both readings changed them.
    (["1,100.00", "abc"], "reading_repreview"),
])
def test_balance_and_unit_readings_pending_together(client, database, make_case, balances, code):
    cid = make_case("Synthetic former balance and unit readings")
    raw = _ledger(balances, [NARRATIVES[0]] * 2)
    view = preview(client, cid, raw)
    _former(database, view, unit_statement_reading.RECEIPT_KEY, table_import.BALANCE_READING_RECEIPT_KEY)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", code), job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
    view = preview(client, cid, raw)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2, job
