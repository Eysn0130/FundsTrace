"""Record remarks, ambiguous scales and the unit-statement reading gate (R1).

The former reading is a compatibility control. A declared conversion must
also pass independent expectations for the affected rows and exact amounts.
"""
import io
import json
import zipfile
from decimal import Decimal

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
    """A closed narrative (以…为准) is released; one whose 以 the former cue reads (不足以) is held as main."""
    from app import unit_suspicion
    raw = csv_bytes(records([note] * 4))
    if not unit_suspicion.release(note):
        assert read(raw, profile) == read(raw, profile, reading=False)
        return
    amounts, held = read(raw, profile)
    assert amounts == AMOUNTS and [reason for _row, reason in held] == ["transaction_valid"] * 4
    # The former reading withheld the region: what the reading gate compares.
    assert read(raw, profile, reading=False)[0] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_a_remark_mentioning_a_quantity_reads_as_on_main(profile):
    """A remark the former cue finds and that holds a number is not released (advisor's ruling on eca0e51):
    a quantity cannot be told reliably from a scale statement."""
    for note in ("本行ATM存款2万元", "本行代发工资3笔共计5千元"):
        raw = csv_bytes(records(["", note, "", ""]))
        assert read(raw, profile) == read(raw, profile, reading=False)
        assert read(raw, profile)[0] == []


# The narrow release (final review of 5403cc9): kept by the real-case replays.
# Closed narrative phrases (以…为准, 不足以, 可以 …): released in remark and summary cells; 对方户名, a mapped
# column, reads as main.
RELEASED = ["可用余额以银行系统记录为准", "以账户余额为主", "备注：以账户余额为主核对",
            "余额不足，以实际扣款为准", "冲正后余额以次日对账单为准", "可以正常使用"]


@pytest.mark.parametrize("place", ["remark", "summary", "other"])
@pytest.mark.parametrize("note", RELEASED)
def test_an_ordinary_remark_states_no_unit(note, place):
    column = {"remark": NOTE, "summary": SUMMARY, "other": NAME}[place]
    raw = csv_bytes(records([note] * 4, column))
    if place == "other":
        assert read(raw) == read(raw, reading=False)
    else:
        amounts, held = read(raw)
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
    # Review of c718124: 计价/计量 with what they name, further counting verbs, longer objects,
    # an object ending the cell, an object only partly narrative, a non-unit word after 按 or a colon.
    "计价:卢比", "计价：里拉", "计量:克朗", "金额计价卢比", "金额计价为里拉", "金额计价：美刀", "余额计价克朗",
    "金额折合卢比计价", "余额以卢比汇总", "余额以林吉特顯示", "手续费按克朗录入", "支出按卢比记帐", "收入以卢比入帐",
    "余额以卢比结存", "支出以卢比展示", "余额以卢比折算", "收入以里拉换算", "余额以马来西亚林吉特计",
    "收入以印度尼西亚卢比结算", "余额以卢比", "收入按里拉", "金额以实际卢比入帐", "金额按合同里拉统计",
    "金额以实际支付卢比为准", "余额按分支付", "手续费以分支付", "交易金额：美分支付",
    # External review of c00dfb3 (items 1 to 3), and numbers or numerals beside a counting verb.
    "交易金额按千万列示", "交易金额按千列示", "本笔2万元，交易金额按（1万元）显示", "本笔2万元，交易金额按1万元显示",
    "金额按照每格1万元显示", "交易金额按“1分”记录", "金额按原值÷100显示", "金额按原值除以100显示",
    "导出金额按原值的1/100显示", "导出金额按小数点右移两位显示", "2026-07-01 10:00:00到账，余额以实际为准",
    # Real-case review of 693ac4c: what must still keep the region.
    "余额以卢比", "收入按里拉", "金额=10000", "单位:100", "倍率:100",
    # Review of 92f0aa8: an object holding a word outside the narrative and business words; 可以; 计价 right before.
    "金额以卢比记录", "金额以卢比交易", "支出按林吉特记录", "金额以卢比金额列示", "余额以里拉余额显示",
    "金额按克朗账户结算", "金额以卢比资金入账", "金额可以卢比结算", "计价卢比",
    # Review of c3891c4: a name after a connector is still the object; any object after 以/按 with 余额 and the like.
    "计价:卢比（某某公司）", "计价：克朗集团", "计量:卢比有限公司", "计价为里拉（集团结算）",
    "余额以卢比导出", "收入以里拉标价", "支出以（卢比（某公司）计数",
    # Declarations the first R1 build already kept.
    "金额单位：万元", "以下金额以分计", "单位：元", "单位(分)", "本表以分计", "交易成功，金额单位：万元",
    "注：以下金额以分计", "本表金额已乘100", "面额", "退款金额按万元列示", "余额以千元为准"]


@pytest.mark.parametrize("place", ["remark", "summary", "other", "footer"])
@pytest.mark.parametrize("statement", DECLARATIONS)
def test_every_declaration_wording_keeps_the_region(statement, place):
    """No declaration wording is released: every one reads exactly as the former reading (main)."""
    from app import unit_suspicion
    column = {"remark": NOTE, "summary": SUMMARY, "other": NAME, "footer": NOTE}[place]
    rows = records([""] * 4) if place == "footer" else records(["", "", statement, ""], column)
    if place == "footer":
        # A label cell and a statement cell after the records: no transaction of its own.
        rows.append(["注", "", "", "", "", "", "", "", statement])
    raw = csv_bytes(rows)
    assert not unit_suspicion.release(statement)
    if statement in {"本笔及其余各笔金额以万元计", "本笔与本表金额以分计"}:
        assert read(raw) == ([], [(n, "unknown_unit") for n in range(2, 6)])
    else:
        assert read(raw) == read(raw, reading=False)


@pytest.mark.parametrize("note", ["本笔金额以万元列示", "本行金额以万元列示", "本笔金额以万元计", "本笔金额以美分计",
                                  "本行金额以分计", "本行金额折合USDT入账", "本笔金额USDT", "本笔起按万元计"])
def test_a_row_scoped_statement_reads_as_main(note):
    raw = csv_bytes(records(["", "", note, ""]))
    assert read(raw) == read(raw, reading=False)


@pytest.mark.parametrize("note", ["金额以美刀计", "金额以10000核算", "金额以「USDT」计", "金额以元表示", "本表币种：港币"])
def test_a_scale_or_currency_remark_under_a_heading_in_ten_thousands_reads_as_main(note):
    raw = (csv_bytes(records(["", note, "", ""])).replace("交易金额".encode(), "交易金额(万元)".encode(), 1))
    assert read(raw) == read(raw, reading=False)
    assert read(raw.replace(",CNY,".encode(), ",USD,".encode())) == read(raw.replace(",CNY,".encode(), ",USD,".encode()),
                                                                     reading=False)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize("note", ["本表金额以万元列示", "本表金额单位为万元"])
def test_a_scoped_declaration_in_a_remark_still_scales_every_row(note, profile):
    amounts, held = read(csv_bytes(records([note, "", "", ""])), profile)
    assert amounts == ["10300.00", "20300.00", "30300.00", "40300.00"]
    assert [reason for _row, reason in held] == ["transaction_valid"] * 4


@pytest.mark.parametrize("cover", ["金额单位：万元", "以下金额以分计"])
def test_a_declaration_above_the_header_still_withholds_rows_with_narratives(cover):
    amounts, held = read(csv_bytes(records([NARRATIVES[1]] * 4), cover=cover), start=3)
    assert amounts == [] and {reason for _row, reason in held} == {"unknown_unit"}


def test_a_scaled_heading_still_scales_rows_with_narratives():
    raw = csv_bytes(records([NARRATIVES[1]] * 4)).replace("交易金额".encode(), "交易金额(万元)".encode(), 1)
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


def test_a_labelled_date_is_no_record_row():
    """制表日期：… in the time column does not make a footer line a record row: as main."""
    rows = records([""] * 4)
    rows.append(["制表日期：2026-07-09", "", "", "", "", "", "", "", "账户余额不足以扣款"])
    assert read(csv_bytes(rows)) == read(csv_bytes(rows), reading=False)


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
    ([NARRATIVES[1]] * 4, AMOUNTS),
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
    raw = csv_bytes(records([NARRATIVES[1]] * 4))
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


@pytest.mark.parametrize("recorded,conflicts", [({}, [3]), ({"unit_statement": "unit-statement-reading-v1"}, []),
                                              ({"unit_statement": "unit-statement-reading-v2"}, [])])
def test_zero_scale_review_reads_a_committed_original_as_its_source_did(monkeypatch, recorded, conflicts):
    """trace_review rechecks a committed original's zero rows by the unit reading its source records:
    a source committed before R1 keeps the former reading (the remark withheld the region)."""
    import contextlib
    from app import db, import_originals
    from app.services import trace_review

    physical = [HEADER, *records([NARRATIVES[1], "", ""])]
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
    raw = _ledger(balances, [NARRATIVES[1]] * 2)
    view = preview(client, cid, raw)
    _former(database, view, unit_statement_reading.RECEIPT_KEY, table_import.BALANCE_READING_RECEIPT_KEY)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", code), job
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
    view = preview(client, cid, raw)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 2, job



# External review of c00dfb3 (Codex Astra): its 40 synthetic scenarios, through the parser (the import
# carriers and the prepared sessions are covered above). Shared table: R2 and R3 pay 2 and 3; C9 summary,
# C10 remark, C11 an extra field. For each: the factor in yuan per table unit, or None for a row-scoped
# statement the former reading converts on its own row. No booked row may differ from its true amount.
ASTRA_HEADER = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "交易币种", "摘要",
                "备注", "附加字段"]
ASTRA_SCOPED = "本行出具的全部流水金额以万元列示"
ASTRA_CASES = [
    ("ten_million", "交易金额按千万列示", "备注", "10000000"),
    ("quoted_quantity", "本笔2万元，交易金额按（1万元）显示", "备注", "10000"),
    ("each_cell", "金额按照每格1万元显示", "附加字段", "10000"),
    ("cents", "交易金额按“1分”记录", "摘要", ".01"),
    ("division", "金额按原值÷100显示", "摘要", "100"),
    ("shift", "导出金额按小数点右移两位显示", "附加字段", ".01"),
    ("fraction", "导出金额按原值的1/100显示", "备注", "100"),
    ("row_scope", ASTRA_SCOPED, "格式交易行", "10000"),
    ("footer_scope", ASTRA_SCOPED, "表尾", "10000"),
    ("english", "Amounts in thousands of CNY", "表尾", "1000"),
    ("english_10k", "Amounts in 10k CNY", "备注", "10000"),
    ("traditional", "金額單位：萬元", "备注", "10000"),
    ("caption", "所有交易金额（人民币万元）", "备注", "10000"),
    ("ordinary_hold", "账户余额足以支付本期分摊费用", "备注", "1"),
    ("ordinary", "本行ATM存款2万元", "备注", "1"),
    ("bound", "本表金额以万元列示", "备注", "10000"),
    ("mixed_hold", "本笔2万元，金额单位：万元", "备注", "10000"),
    ("footer_hold", "金额单位：万元（下同）", "表尾", "10000"),
    ("newline", "本笔2万元，\n金额单位：仟元", "备注", "1000"),
    ("capital", "交易金额以壹仟元列示", "摘要", "1000"),
    ("full_width", "金额（单 位 ： 万 元）", "附加字段", "10000"),
    ("unit_end", "金额单位：人民币万元整", "备注", "10000"),
    ("normal_scope", ASTRA_SCOPED, "备注", "10000"),
    ("row_only", "本笔金额以万元列示", "备注", None),
    ("scope_control", "", "格式交易行", "1"),
    ("one_scale", "交易金额按千列示", "备注", "1000"),
    ("no_brackets", "本笔2万元，交易金额按1万元显示", "备注", "10000"),
    ("named_division", "金额按原值除以100显示", "摘要", "100"),
    ("normal_time", ASTRA_SCOPED, "仅金额分组", "10000"),
    ("normal_amount", ASTRA_SCOPED, "仅时间带偏移", "10000"),
    ("named_scope", "本行出具的各笔流水金额以万元列示", "表尾", "10000"),
    ("ordinary_control", "账户余额足以支付本期费用", "备注", "1"),
]
def astra_table(note, place, suffix=".csv"):
    rows = [ASTRA_HEADER.copy(),
            ["2026-07-01 10:00:00", "SYN-A", "合成甲", "SYN-B", "合成乙", "出", "2", "CNY", "", "", ""],
            ["2026-07-02 10:00:00", "SYN-A", "合成甲", "SYN-B", "合成乙", "出", "3", "CNY", "", "", ""]]
    if place == "表尾":
        rows.append(["注"] + [""] * 8 + [note, ""])
    else:
        if place in {"格式交易行", "仅金额分组", "仅时间带偏移"}:
            if place != "仅金额分组":
                rows[1][0] += "+08:00"
            rows[1][6] = "1200" if place == "仅时间带偏移" else "1 200"
            place = "备注"
        rows[1][ASTRA_HEADER.index(place)] = note
    if suffix == ".xlsx":
        book = Workbook()
        for i, row in enumerate(rows):
            book.active.append([int(v) if i and j == 6 and v.isdigit() else v for j, v in enumerate(row)])
        stream = io.BytesIO()
        book.save(stream)
        book.close()
        return stream.getvalue()
    out = io.StringIO(newline="")
    import csv
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode()


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
@pytest.mark.parametrize("key,note,place,factor", ASTRA_CASES, ids=[case[0] for case in ASTRA_CASES])
def test_scale_and_scope_scenarios_require_independent_amounts(key, note, place, factor, suffix):
    raw = astra_table(note, place, suffix)
    current = table_import.parse(raw, suffix=suffix)
    # A table-wide assignment and a row-only assignment have different scopes.
    expected = {"bound": ["20000.00", "30000.00"], "row_only": ["20000.00", "3.00"],
                "scope_control": ["1200.00", "3.00"]}.get(key, [])
    assert [str(row["amount"]) for row in current["rows"]] == expected
    if not expected:
        assert [(r["source_row"], r["reason_code"]) for r in current["records"] if r["source_row"] in (2, 3)] == [
            (2, "unknown_unit"), (3, "unknown_unit")]


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
def test_astra_former_session_books_nothing_wrong(client, database, make_case, carrier):
    """Astra's prior-session scenario: a session prepared by the former reading with the quoted quantity.
    Both readings hold the region now, so it commits and books nothing."""
    cid = make_case(f"Astra prior session {carrier}")
    raw = astra_table("本笔2万元，交易金额按（1万元）显示", "备注")
    with unit_statement_reading.reading(False):
        if carrier == "directory":
            response = client.post(f"/api/v1/cases/{cid}/imports/directory/preview", files=[("files", ("s.csv", raw))])
            assert response.status_code == 200, response.text
            view = response.json()
        elif carrier == "zip":
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as target:
                target.writestr("s.csv", raw)
            view = preview(client, cid, stream.getvalue(), "s.zip")
        else:
            view = preview(client, cid, raw)
    _former(database, view)
    job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert job["result"]["ok"] == 0
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0


@pytest.mark.parametrize("caption", ["订单金额（百度）", "金额（万达广场）", "所有交易金额（人民币万元）", "金额(万元)"])
def test_a_bracketed_caption_requires_a_scale_word(caption):
    raw = csv_bytes(records(["", caption, "", ""]))
    if caption in {"金额(万元)", "所有交易金额（人民币万元）"}:
        assert read(raw) == ([], [(n, "unknown_unit") for n in range(2, 6)])
    else:
        assert read(raw)[0] == AMOUNTS


@pytest.mark.parametrize("amount_headers", [("交易金额", "金额"), ("交易金额", "交易金额")])
def test_a_table_scale_without_one_distinct_original_amount_column_holds_the_region(amount_headers):
    raw = (f"交易时间,本方账号,对方账号,收付标志,{','.join(amount_headers)},交易币种,备注\n"
           "2026-07-01 10:00:00,SYN-A,SYN-B,出,2,2,CNY,本表金额以万元列示\n"
           "2026-07-02 10:00:00,SYN-A,SYN-B,出,3,,CNY,\n").encode()
    assert read(raw, reading=False)[0] == ["20000.00", "30000.00"]
    assert read(raw) == ([], [(2, "unknown_unit"), (3, "unknown_unit")])


@pytest.mark.parametrize("note,where", [("本行开具的各笔流水金额以万元列示", "备注"),
                                       ("导出金额 = 原值 ÷ 100", "摘要"),
                                       ("Amounts in billions of CNY", "表尾")])
def test_an_ambiguous_scale_never_reaches_observations_or_an_old_ready(client, database, make_case, note, where):
    raw = astra_table(note, where)
    cid = make_case("Synthetic R1 ambiguous scale")
    with unit_statement_reading.reading(False):
        view = preview(client, cid, raw)
    _former(database, view)
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", unit_statement_reading.REPREVIEW), job
    view = preview(client, cid, raw)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 0, job
    base = f"/api/v1/cases/{cid}"
    assert client.get(base + "/flows?granularity=observations").json()["total"] == 0
    journal = client.get(f"{base}/imports/{view['import_id']}/records").json()["items"]
    assert [(r["source_row"], r["reason_code"]) for r in journal if r["source_row"] in (2, 3)] == [
        (2, "unknown_unit"), (3, "unknown_unit")]


@pytest.mark.parametrize("note,before,after,kind", [
    ("可用余额以银行系统记录为准", [], ["2.00", "3.00"], "added"),
    ("导出金额 = 原值 ÷ 100", ["2.00", "3.00"], [], "removed"),
])
def test_the_unit_reading_rereads_once_or_waits_for_in_place_confirmation(client, database, make_case, monkeypatch,
                                                           note, before, after, kind):
    from app.services import upgrade_reread
    from test_cross_source_support import cold_reopen
    from test_table_currency_region_lifecycle import receipt
    cid = make_case("Synthetic R1 upgrade")
    base = f"/api/v1/cases/{cid}"

    def amounts():
        items = client.get(base + "/flows?granularity=observations").json()["items"]
        return sorted(item["amount"] for item in items)

    with monkeypatch.context() as former:
        former.setattr(unit_statement_reading, "version", lambda: 0)
        former.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION - 1)
        view = preview(client, cid, astra_table(note, "备注"))
        job = complete(client, cid, view)
    assert job["stage"] == "done", job
    assert unit_statement_reading.RECEIPT_KEY not in job["result"]["readings"]
    assert amounts() == before
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}
    state = client.get(base + "/reread").json()
    if kind == "removed":
        # When the entire source is now held, a fresh upload wouldn't
        # auto-commit. P5 preserves the old registration until confirmation.
        assert state["state"] == "none" and not state["revert_available"], state
        [held] = state["needs_review"]
        assert (held["source_id"], held["reason"]) == (view["import_id"], "reread_needs_review")
        assert amounts() == before
        reviewed = client.post(f"{base}/reread/sources/{held['source_id']}/preview")
        assert reviewed.status_code == 200, reviewed.text
        current = complete(client, cid, reviewed.json())
        assert current["stage"] == "done" and current["result"]["ok"] == 0, current
        cold_reopen(database)
        assert amounts() == after
        assert client.get(base + "/reread").json()["needs_review"] == []
        assert receipt(client, cid, view["import_id"]) == job["result"]
        return
    assert state["state"] == "current", state
    assert (state["summary"][kind], state["summary"]["by_currency"][0][kind + "_amount"]) == (2, "5.00")
    assert receipt(client, cid, view["import_id"]) == job["result"]
    cold_reopen(database)
    assert amounts() == after
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    restored = client.post(base + "/reread/revert", json={"expected_revision": state["revert_revision"]})
    assert restored.status_code == 200, restored.text
    assert amounts() == before

@pytest.mark.parametrize("note", ["2031年计量器具送复检", "企业本币本行异地取现手续费", "本行取现，手续费3.25元",
                                    "测试账户提示，余额请以账户余额为主/SYN-6581服务单"])
@pytest.mark.parametrize("column", [NOTE, SUMMARY])
def test_v2_business_notes_retain_their_amounts_without_changing_v1(note, column):
    raw = csv_bytes(records([note, "", "", ""], column))
    # The older note-only cue did not inspect ordinary 摘要 or account names.
    full_statement = "余额" in note
    for version in (1, 2, 1, None):
        amounts, _ = read(raw, reading=version)
        assert amounts == ([] if version == 1 and (column == NOTE or full_statement) else AMOUNTS)
    identity = csv_bytes(records([note, "", "", ""], NAME))
    assert read(identity, reading=2) == read(identity, reading=1)
    assert read(identity)[0] == ([] if full_statement else AMOUNTS)


@pytest.mark.parametrize("tail", ["100", "货款，金额单位：万元", "按分计", "所有交易金额均已缩小100倍",
                                  "交易金额均为万元人民币", "交易金额均为美元", "每笔数字扩大百倍", "合成订单，本表以分计", "余额×100", "交易金额(千元)"])
def test_v2_disclaimer_never_masks_a_second_scale(tail):
    note = "测试账户提示，余额请以账户余额为主/" + tail
    assert read(csv_bytes(records([note, "", "", ""])))[0] == []


@pytest.mark.parametrize("standalone", [False, True])
def test_v1_preview_requires_repreview_before_booking_a_v2_activity(client, database, make_case, standalone):
    cid = make_case("Synthetic historical activity reading")
    raw = csv_bytes(records(["2031年计量器具送复检", "", "", ""]))
    view = preview(client, cid, raw)
    key = view["import_id"]
    request = json.loads(database.q("select request_json from import_sessions where import_id=?", [key])[0]["request_json"])
    if standalone:
        request["_readings"].pop("unit_statement")
        request["_unit_statement_reading"] = 1
    else:
        request["_readings"]["unit_statement"] = 1
    database.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request), key])
    job = complete(client, cid, view)
    assert (job["stage"], job["error_code"]) == ("error", unit_statement_reading.REPREVIEW)
    assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
    after = complete(client, cid, preview(client, cid, raw))
    assert after["stage"] == "done" and after["result"]["ok"] == 4
    assert after["result"]["readings"]["unit_statement"] == "unit-statement-reading-v3"


@pytest.mark.parametrize("other,accepted", [
    ("08", True), ("SYN-8301", True), ("商户参考", True),
    ("senderId=0000000000@paymentId=00230134@confirmId=01000000", True),
    ("扣除工资800元后是2500元", True), ("扣除工资800元后每格是100元", False),
    ("存折转账", True), ("存折取款", True), ("商户折扣", True),
    ("存折转账每100折1元", False), ("商户折扣，金额按分计", False),
    ("实付数每100计1元", False), ("按每100折1元", False), ("每千算一元", False),
    ("本期交易值按0.01元计", False), ("每格代表0.01元", False),
    ("原单每个数相当于一角", False), ("一个格表示100元", False),
    ("实付数按原数/100计算", False), ("实付数仅为原数的百分之一", False), ("CNY,1/100", False),
    ("实付数*0.01", False), ("以实收数的千分之一表示", False), ("账单数值调为原数的一成", False),
    ("交易额按1:100记账", False), ("导出交易额仅显示实际的1/100", False),
    ("收支以港币记账", False), ("本期收支按HKD列账", False), ("每项1/100", False),
    ("收付均使用欧元", False), ("交易额*100", False), ("账务按千计", False),
    ("10000000,以港币记账银行", False), ("1:100", False), ("按港币", False),
    ("交易金额除100后入账", False), ("交易金额已除100", False), ("交易金额乘10后显示", False),
    ("100", False), ("USD", False), ("按分计", False), ("余额÷100", False),
    ("amountId=0000000000@paymentId=00230134@confirmId=01000000", False)])
def test_only_the_reference_after_a_repeated_notice_is_read_as_a_code(other, accepted):
    headers = [*HEADER, "交易余额", "交易流水号"]
    prefix = "测试账户通知，余额请以账户余额为主/"
    source = records([prefix + "98765432,测试银行", prefix + other, "", ""])
    for index, row in enumerate(source):
        row.extend(["", f"SYN-BANK-{index}"])
    raw = ("\n".join(",".join(_quote(value) for value in row) for row in [headers, *source]) + "\n").encode()
    assert read(raw, reading=1)[0] == []
    assert read(raw, reading=2)[0] == (AMOUNTS if accepted else [])
    if other == "08":
        assert read(csv_bytes(records([prefix + other, "", "", ""])))[0] == []
        other_column = raw.replace("测试账户通知".encode(), "其他账户通知".encode(), 1)
        assert read(other_column)[0] == []

@pytest.mark.parametrize("note", ["本行取现，手续费3.25元，金额按分计", "本行取款，手续费3.25万元", "本行取款100元"])
def test_the_cash_fee_label_cannot_authorize_a_scale_or_rewrite_the_amount(note):
    assert read(csv_bytes(records([note, "", "", ""])))[0] == []


@pytest.mark.parametrize("note", [
    "理事单位会费650元", "单位会费2000元",
    "收费项目：对公人民币转账和汇款（普通汇）-对公资金划转本行异地 客户编号12345678",
    "结算服务业务手续费（单位）", "存款账户业务手续费(单位)",
    "用途：不同面额充值卡费用备注：零钱包",
])
def test_fee_description_is_not_a_table_unit(note):
    raw = csv_bytes(records([note, "", "", ""]))
    assert read(raw, reading=1)[0] == []
    assert read(raw, reading=2)[0] == AMOUNTS
    for extra in ("；全表按分计", "，交易金额减半", " 以美元记账"):
        assert read(csv_bytes(records([note + extra, "", "", ""])), reading=2)[0] == []


NOTICE = "测试账户本行通知，余额请以账户余额为主/"
BANK_HEADER = [*HEADER, "交易余额", "交易流水号"]


def bank_rows(notes, *, scale=1, n=130, since=0, currency="CNY"):
    """One account whose balance closes at every step; ``scale`` multiplies the amounts from row ``since`` on."""
    rows, balance = [], Decimal("50000.00")
    for i in range(n):
        amount = Decimal(i % 37 + 1) + Decimal("0.03")
        balance += amount if i % 2 else -amount
        rows.append([f"2026-07-{i // 24 + 1:02} {i % 24:02}:00:00", "SYN-0001", "0000-SYN-PEER", "合成乙", "入" if i % 2 else "出",
                     f"{amount * (scale if i >= since else 1):.2f}", currency, "", notes[i] if i < len(notes) else "",
                     f"{balance:.2f}", f"SYN-BANK-{i}"])
    return rows


def bank_table(notes, *, tail=(), **shape):
    return ("\n".join(",".join(_quote(value) for value in row) for row in [BANK_HEADER, *bank_rows(notes, **shape), *tail])
            + "\n").encode()


def held(raw, reading=None, suffix=".csv"):
    """(booked rows, physical rows held for their unit)."""
    plan = table_import.parse(raw, suffix=suffix, _unit_statement=reading)
    return len(plan["rows"]), [r["source_row"] for r in plan["records"] if r["reason_code"] == "unknown_unit"]


DESCRIPTIONS = [NOTICE + tail for tail in ("SYN6581A服务单", "SYN6582B转账", "SYN6583C货款")]


def test_v3_three_descriptions_after_one_printed_notice_state_no_unit():
    raw = bank_table(DESCRIPTIONS)
    assert held(raw) == (130, [])
    assert held(raw, 2)[0] == held(raw, 1)[0] == 0
    # Two descriptions, one of them twice or in other letters, are not three.
    assert held(bank_table([*DESCRIPTIONS[:2], DESCRIPTIONS[1]]))[0] == 0
    assert held(bank_table([NOTICE + name + "退款" for name in ("SYN6581", "syn6581", "Syn6581")]))[0] == 0
    # The notice has to be the same word for word, half- and full-width marks included.
    for other in ("其他账户本行通知，余额请以账户余额为主/", NOTICE.replace("，", ",")):
        assert held(bank_table([*DESCRIPTIONS[:2], other + "SYN6583C货款"]))[0] == 0
        assert held(bank_table([*DESCRIPTIONS, other + "SYN6584D货款"]))[0] == 0


def test_v3_an_unknown_name_behind_a_reference_waits_on_its_own_row_however_often_it_is_printed():
    unknown = [NOTICE + f"SYN658{i}D合成业务" for i in range(4, 7)]
    assert held(bank_table([*DESCRIPTIONS, *unknown])) == (127, [5, 6, 7])
    assert held(bank_table([*DESCRIPTIONS, *[NOTICE + f"SYN658{i}D理财起息" for i in range(4, 7)], NOTICE + "huankuan"])) == (130, [])


MEASURES = """以分计 按分计 单位：万元 金额单位：万元 SYN6584D货款3万元 货款按千计 USD 美元 折合港币 比例1 100 SYN6584D货款，本表以分计
金额均为万元 余额×100 0.01 千元 按HKD列账 以K计 按K计 以W计 以M计 K计 数以K为准 K W M 10K thousand inthousands in-thousands x1000 X100
以ｋ计 以Ｗ计 １０Ｋ 以佰计 按佰计 按拾计 以兆计 佰位 后三位省略 省略三位 去掉三个零 去掉后三位 后面补三个零 抹去尾数三位 左移两位 缺两位
补两个0 后补00 以镑计 以便士计 按港纸计 按日钞计 美钞 欧罗 以美计 RM KRMB RMBK CNYK USDK USD1000 yuan 以yuan计 fen 以fen计 wanyuan
US$ HK$ S$ 佰 拾 百 SYN6584D以K计 SYN6584D万 SYN6584D省略三位
12500W 123456W 1234567K 12345678K SCALE1024 UNIT0100 AMOUNT0100 WANYUAN0001 THOUSAND0001 RATE7250 FACTOR0100 PERCENT0100
USDTOHKD7800 CURRENCYHKD0001 CNYPERUSD7100 120000 125000 01000000 英磅 翻番 翻十番 精确到十 美纸 坡纸 十进 对半 半数
数据已扩10000 数据增大10000 inK kilo tens
US USA SG JP JPN EU CN CNH SEN HAO HUND 98765432,EXPRESSED-IN-SEN 98765432,ALL-IN-SEN 98765432,PER-MILLE
CENTS1234 LAKH1234 CRORE1234 GRAND1234 KILO1234 DANWEI1234 BEILV0100 DECIMAL2024""".split()


@pytest.mark.parametrize("tail", MEASURES)
def test_v3_a_measure_after_the_notice_still_holds_the_table(tail):
    assert held(bank_table([*DESCRIPTIONS, NOTICE + tail]))[0] == 0
    # Printing it behind three references makes no name of it.
    if "一" <= tail[0] <= "鿿":
        assert held(bank_table([*DESCRIPTIONS, *[NOTICE + f"SYN658{i}D{tail}" for i in range(4, 7)]]))[0] == 0


@pytest.mark.parametrize("tail", ["以K计", "thousand", "按佰计", "10K", "后三位省略", "USD1000", "12500W", "去掉三个零"])
def test_v3_a_bare_scale_is_no_reference_behind_a_notice_with_an_organisation(tail):
    raw = bank_table([NOTICE + "98765432,测试银行", NOTICE + tail])
    assert held(raw)[0] == 0
    assert held(bank_table([NOTICE + "98765432,测试银行", NOTICE + "SYN-8301"])) == (130, [])


def test_v3_a_unit_note_beside_the_notice_still_holds_the_table():
    assert held(bank_table([*DESCRIPTIONS, "单位：万元"]))[0] == 0
    assert held(bank_table(DESCRIPTIONS, tail=[["单位：万元", *[""] * 10]]))[0] == 0


UNREAD = NOTICE + "合成甲，乙丙"


def test_v3_words_that_name_no_measure_hold_their_own_row():
    assert held(bank_table([*DESCRIPTIONS, UNREAD])) == (129, [5])
    # Without a notice established in this column, or with some or all figures in another scale, the table waits.
    assert held(bank_table([*DESCRIPTIONS[:2], UNREAD]))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, UNREAD], scale=100))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, UNREAD], scale=100, since=65))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, UNREAD], scale=100, since=70))[0] == 0
    # Most steps close by no factor at all.
    assert held(bank_table([*DESCRIPTIONS, UNREAD], scale=7, since=26))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, UNREAD], n=20))[0] == 0


@pytest.mark.parametrize("tail", ["4.03", "zz", "98765432,SYNTHETIC TRADING CO"])
def test_v3_a_rare_remark_that_states_no_scale_holds_its_own_row(tail):
    assert held(bank_table([*DESCRIPTIONS, NOTICE + tail]))[0] == (0 if tail == "4.03" else 129)
    assert held(bank_table([*DESCRIPTIONS, *[NOTICE + tail] * 2]))[0] == 0  # more than one row in a hundred
    assert held(bank_table([*DESCRIPTIONS, NOTICE + tail], scale=100))[0] == 0


def test_v3_a_remark_repeating_the_rows_own_amount_is_no_scale():
    rows = bank_rows([*DESCRIPTIONS, "", NOTICE + "250000"])
    def shifted(amount):
        out, step = [list(row) for row in rows], Decimal(amount) - Decimal(rows[4][5])
        out[4][5] = f"{amount}.00"
        for row in out[4:]:
            row[9] = str(Decimal(row[9]) - step)
        return ("\n".join(",".join(_quote(v) for v in row) for row in [BANK_HEADER, *out]) + "\n").encode()
    assert held(shifted(250000)) == (129, [6])
    assert held(shifted(250001))[0] == 0
    rows[4][8] = NOTICE + "100000"
    assert held(shifted(100000))[0] == 0


OWN = [*DESCRIPTIONS, NOTICE + "98765432,测试银行"]
PASSING = ["USD20481", "摊位费合成", "合成百货公寓", "合成万佳货款", "合成万科物业", "房租三千", "2026.7.10-2026.8.9租百",
           "20481993w合成往来", "（5万十20481）", "合成百货行", "收2041元补万3075元"]


def remark_table(notes, change=None, *, remarks=230, n=300):
    """A bank table where hundreds of payers' own remarks stand behind the one notice."""
    rows = bank_rows(notes, n=n)
    for i, row in enumerate(rows[len(notes):len(notes) + remarks]):
        row[8] = NOTICE + "合成" + chr(0x8700 + i) + "往来"
    if change:
        change(rows)
    return ("\n".join(",".join(_quote(value) for value in row) for row in [BANK_HEADER, *rows]) + "\n").encode()


@pytest.mark.parametrize("tail", PASSING)
def test_v3_a_word_of_size_in_one_payers_remark_concerns_that_row_alone(tail):
    notes, at = [*OWN, NOTICE + tail], len(OWN)
    assert held(remark_table(notes)) == (300, [])
    # Its balance does not move by that figure: that row alone waits.
    def wrong(rows):
        rows[at][5] = "777.77"
    assert held(remark_table(notes, wrong)) == (299, [at + 2])
    # The same remark again and again may be the table's.
    assert held(remark_table([*OWN, *[NOTICE + tail] * 4]))[0] == 0


SCALED = """后三位省略 末三位省略 省略后4位 已省略000 去掉4个0 抹去后3位 数据少3位 已去3个零 缺4个0 数据已扩10000 扩100 增大100 后补四个零 后面加3个0
尾部加000 前移4位 10000比1 1比10000 精确到万位 保留到万 四舍五入到千 数据千位制 W代表万 1K 分币 分制 分账单 以毫计 万为主 均万 账单万 缩小100
以美计 只到元 到元为止 取到百 尾三位略 三位略 数据百位 万元制 按元 放大百倍 统一百元 本表以分计 单位：万元
漏掉三个零 丢了三个零 砍掉三个零 三个零未打 三个零没印 零没写全 差三个零 差4个零 差三位 短三位 小三位 尾零未印 省掉万字 略去万字 万字省略
少写了万 漏写万 省万 去千 舍百 只记万 整万 简写万 基数万 千做基数 单元万 量级万 万级 起点万 大约万 换成万 换成分 转成分 变成分 元换分 元当万
把元当分 分结算 分核算 分填写 分登记 大了100 小了1000 高两位 低三位 1等于1000 一个数当一千 后面加3个0 隐藏三个零 遗漏三个零 三个零丢失 错位三个零 脱敏三位 掩码三位 接口返回分 字段存分 数据库存分 系统默认千 默认万 外国货币 当地货币 并非元
所有金额×100 各笔省略三位 以K计 thousand 全部翻十番 以下按佰计""".split()


# Read since v2 as a payer's bare number or code where the column names organisations behind the notice.
BARE = "120000 125000 01000000 inK tens US USA SG JP JPN EU CN CNH SEN HAO HUND SYN6584D货款3万元".split()


@pytest.mark.parametrize("tail", [*SCALED, *(tail for tail in MEASURES if tail not in BARE)])
def test_v3_a_remark_that_could_tell_a_scale_holds_the_table_among_any_number_of_others(tail):
    assert held(remark_table([*OWN, NOTICE + tail]))[0] == 0


@pytest.mark.parametrize("tail", ["数据10000X", "末尾添3个0", "金额省略", "漏掉三个零"])
def test_v3_what_names_figures_alone_is_no_payers_matter(tail):
    """The first three are not taken up as statements at all, now as before this reading: a known gap."""
    assert not table_movement_units._names_a_matter(tail)


@pytest.mark.parametrize("times, unit", [(10000, "元"), (1, "万元"), (1, "万")])
def test_v3_amounts_in_one_other_scale_hold_the_table(times, unit):
    def change(count):
        def run(rows):
            for row in rows[60:60 + count]:
                row[8] = NOTICE + f"合成万佳货款{Decimal(row[5]) * times:f}{unit}"
        return run
    assert held(remark_table(OWN, change(1))) == (299, [62])
    for count in (2, 3, 10, 30):
        assert held(remark_table(OWN, change(count)))[0] == 0


@pytest.mark.parametrize("wage", ["合成工资{}元", "定价{}元", "合成{}元的书"])
def test_v3_figures_alone_hold_the_table_whatever_other_remarks_state_in_yuan(wage):
    def change(rows):
        rows[AT][8] = NOTICE + "漏万"
        for row in rows[60:66]:
            row[8] = NOTICE + wage.format(row[5])
    assert held(remark_table(OWN, change))[0] == 0
    assert held(remark_table(OWN, lambda rows: (change(rows), rows.reverse())))[0] == 0


@pytest.mark.parametrize("count, books", [(1, True), (2, False), (10, False)])
def test_v3_an_account_in_another_scale_is_not_outweighed_by_the_others(count, books):
    def change(rows):
        for row in rows[100:]:
            row[1] = "SYN-0009"
        for row in rows[40:75]:
            row[8] = NOTICE + f"合成工资{row[5]}元"
        for row in rows[120:120 + count]:
            row[8] = NOTICE + f"合成万佳货款{row[5]}万元"
    assert bool(held(remark_table(OWN, change))[0]) == books


def test_v3_a_price_is_no_contradiction():
    def change(rows):
        for row in rows[60:64]:
            row[8] = NOTICE + f"合成万佳货款{Decimal(row[5]) * 10}元/人"
    assert held(remark_table(OWN, change))[0] == 296


def test_v3_scale_remarks_in_different_words_hold_the_table():
    assert held(remark_table([*OWN, *[NOTICE + f"数据已扩10000第{i}次" for i in range(10)]]))[0] == 0


AT = 80


def misprinted(rows):
    """Row AT moved the balance by 30000 and prints 3.00; what it says is 货款3万元."""
    step = Decimal(30000) - Decimal(rows[AT][5]) * (1 if rows[AT][4] == "入" else -1)
    for row in rows[AT:]:
        row[9] = f"{Decimal(row[9]) + step:.2f}"
    rows[AT][4:6] = ["入", "3.00"]
    rows[AT][8] = NOTICE + "合成万佳货款"


def beside(rows, balance, *, before, account="SYN-0002", time=None, flag="入"):
    """A row of another account (or this one) that prints ``balance``."""
    at = AT if before else len(rows)
    rows.insert(at, [time or rows[min(at, len(rows)) - 1][0], account, "0000-SYN-PEER", "合成乙", flag, "1.07", "CNY", "", "",
                     f"{balance:.2f}", "SYN-BANK-X"])


@pytest.mark.parametrize("case", ["none", "elsewhere", "other sign", "later", "continued", "neighbour"])
def test_v3_no_other_accounts_or_unrelated_balance_proves_a_figure(case):
    def change(rows):
        misprinted(rows)
        after = Decimal(rows[AT][9])
        if case == "elsewhere":
            beside(rows, after - 3, before=True, time=rows[2][0])
            rows.insert(3, rows.pop(AT))
        elif case == "other sign":
            beside(rows, after + 3, before=False)
        elif case == "later":
            beside(rows, after - 3, before=False, account="SYN-0001")
        elif case == "neighbour":
            beside(rows, after - 3, before=True)
        elif case == "continued":
            for row in rows[20:AT]:  # row 20 prints the balance this one would open from, and goes on from there
                row[9] = f"{Decimal(row[9]) + after - 3 - Decimal(rows[19][9]):.2f}" if row is not rows[19] else row[9]
            rows[19][9] = f"{after - 3:.2f}"
    raw = remark_table(OWN, change)
    waiting = [line for line in held(raw)[1]]
    lines = raw.decode().splitlines()
    assert len(waiting) == 1 and "合成万佳" in lines[waiting[0] - 1]


def test_v3_a_row_out_of_order_is_proved_by_the_one_row_it_opens_from():
    def change(rows):
        for at, amount in ((AT - 1, 7000), (AT, 30000), (AT + 1, 900)):  # balances no other row prints
            step = Decimal(amount) - Decimal(rows[at][5]) * (1 if rows[at][4] == "入" else -1)
            for row in rows[at:]:
                row[9] = f"{Decimal(row[9]) + step:.2f}"
            rows[at][4:6] = ["入", f"{amount}.00"]
        rows[AT][8] = NOTICE + "合成万佳货款"
        rows[AT], rows[AT + 1] = rows[AT + 1], rows[AT]
    assert held(remark_table(OWN, change)) == (300, [])


@pytest.mark.parametrize("said", ["30000元", "3.0万元", "30,000元", "30，000元", "3 万元", "3万", "30000", "30000圆", "3千元", "3万圆",
                                  "3萬元", "3仟元", "三千", "RMB30000", "第3笔货款3万元", "3月货款3万元"])
def test_v3_a_row_whose_remark_writes_its_figure_in_another_scale_waits(said):
    def change(rows):
        step = Decimal(3) - Decimal(rows[AT][5]) * (1 if rows[AT][4] == "入" else -1)
        for row in rows[AT:]:
            row[9] = f"{Decimal(row[9]) + step:.2f}"
        rows[AT][4:6] = ["入", "3.00"]
        rows[AT][8] = NOTICE + "合成万佳货款" + said
    assert held(remark_table(OWN, change)) == (299, [AT + 2])


EXCHANGE = NOTICE + "购汇（美元折港币）"


def test_v3_an_exchange_label_holds_its_own_row_where_the_chain_proves_the_scale():
    assert held(bank_table([*DESCRIPTIONS, EXCHANGE])) == (129, [5])
    # A wrong scale, too few steps, more than one in a hundred rows, no established notice, another unit.
    assert held(bank_table([*DESCRIPTIONS, EXCHANGE], scale=100))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, EXCHANGE], n=20))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, EXCHANGE, EXCHANGE]))[0] == 0
    assert held(bank_table([*DESCRIPTIONS[:2], EXCHANGE]))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, EXCHANGE, "单位：万元"]))[0] == 0
    # The table prints the currency converted into: the label could speak of all of it.
    assert held(bank_table([*DESCRIPTIONS, EXCHANGE], currency="HKD"))[0] == 0
    assert held(bank_table([*DESCRIPTIONS, NOTICE + "购汇（美元折人民币）"]))[0] == 0


@pytest.mark.parametrize("tail", [
    "购汇（美元折港币100）", "购汇（美元折算港币）", "购汇（美元折港币）金额", "金额（美元折港币）", "本表（美元折港币）",
    "购汇美元折港币", "（美元折港币）", "购汇（万元折港币）", "购汇（美元折美元）", "购汇（按美元折港币）", "购汇（美元折港币）货款",
    *(name + "（美元折港币）" for name in ("计量单位", "单位", "口径", "列示", "计价", "换算", "记账", "全表", "整表", "全部交易", "所有交易",
                                 "所有流水", "各笔", "每笔", "以下各笔", "此行以下", "本页", "报表", "全账户", "交易均已",
                                 "其余交易", "数据", "流水", "对账单", "原始数据", "后续交易", "现已", "全数"))])
def test_v3_any_other_wording_of_an_exchange_holds_the_table(tail):
    for currency in ("CNY", "USD"):
        assert held(bank_table([*DESCRIPTIONS, NOTICE + tail], currency=currency))[0] == 0


def test_v3_reads_a_workbook_an_archive_and_each_region_the_same_way():
    book = Workbook()
    for row in [BANK_HEADER, *bank_rows([*DESCRIPTIONS, UNREAD])]:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    assert held(stream.getvalue(), suffix=".xlsx") == (129, [5])
    # A notice established in one region says nothing in the next.
    second = [BANK_HEADER, *bank_rows([UNREAD])]
    assert held(bank_table(DESCRIPTIONS, tail=second)) == (130, list(range(133, 263)))


def test_v3_books_and_rereads_a_bank_table_and_returns(client, database, make_case):
    cid = make_case("Synthetic printed notice")
    raw = bank_table([*DESCRIPTIONS, UNREAD])
    view = preview(client, cid, raw)
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (129, 1)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 129
    rows = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations&page_size=200").json()["items"]
    assert sorted(Decimal(row["amount"]) for row in rows) == sorted(
        Decimal(row[5]) for n, row in enumerate(bank_rows([])) if n != 3)


def cn_table(currencies, *, notes=(), n=60, second=None):
    """One account whose balance runs on across rows whose currency cell differs."""
    rows = [row[:6] + [currencies[i] if i < len(currencies) else "CN"] + row[7:] for i, row in enumerate(bank_rows(notes, n=n))]
    more = [BANK_HEADER, *([*row[:6], "CN", *row[7:10], f"SYN-B-{i}"] for i, row in enumerate(bank_rows([], n=10)))] if second else []
    return ("\n".join(",".join(_quote(value) for value in row) for row in [BANK_HEADER, *rows, *more]) + "\n").encode()


def currency_held(raw, reading=None):
    plan = table_import.parse(raw, suffix=".csv", _unit_statement=reading)
    return ([row["currency"] for row in plan["rows"]],
            [r["source_row"] for r in plan["records"] if r["reason_code"] == "invalid_currency"])


def test_v3_cn_beside_cny_in_one_column_is_cny():
    raw = cn_table(["CNY"] * 20)
    assert currency_held(raw) == (["CNY"] * 60, [])
    assert currency_held(raw, 2) == (["CNY"] * 20, list(range(22, 62)))
    # The same account's balance runs on from the CNY rows into the CN rows.
    rows = table_import.parse(raw, suffix=".csv")["rows"]
    balances, amounts = [Decimal(str(r["balance"])) for r in rows], [Decimal(str(r["amount"])) for r in rows]
    assert abs(balances[20] - balances[19]) == amounts[20]
    assert currency_held(cn_table(["人民币", "", "rmb"]))[1] == []


@pytest.mark.parametrize("currencies", [
    [], ["", ""], ["CNY", "USD"], ["CNY", "港币"], ["CNY", "美金"], ["CNY", "HKD"], ["CNY", "韩元"], ["CNY", "XYZ"], ["CNY", "币种待核"]])
def test_v3_cn_alone_or_beside_another_currency_stays_open(currencies):
    booked, waiting = currency_held(cn_table(currencies))
    assert len(waiting) >= 60 - len(currencies) and all(currency != "CN" for currency in booked)
    assert set(range(2 + len(currencies), 62)) <= set(waiting)


def test_v3_cn_is_not_read_by_a_foreign_currency_on_a_held_row_or_by_another_region():
    raw = cn_table(["CNY"] * 5).decode().splitlines()
    cells = raw[40].split(",")
    cells[5], cells[6] = "", "USD"  # a row without an amount
    assert len(currency_held(("\n".join([*raw[:40], ",".join(cells), *raw[41:]]) + "\n").encode())[1]) >= 54
    booked, waiting = currency_held(cn_table(["CNY"] * 5, second=True))
    assert waiting == list(range(63, 73)) and len(booked) == 60


def cn_member(currencies, **heading):
    return cn_table(currencies, n=len(currencies), **heading)


@pytest.mark.parametrize("currencies,open_rows", [
    (["CN"] * 10 + ["CNY"] * 20, 0), (["CNY"] * 20 + ["CN"] * 10, 0), (["USD"] + ["CN"] * 10 + ["CNY"] * 20, 10),
    (["CN"] * 10 + ["CNY"] * 20 + ["USD"], 10), (["说明"] + ["CNY"] * 5 + ["CN"] * 5, 6), (["CN"] * 30, 30)])
def test_v3_cn_reads_alike_in_a_table_and_in_an_archive(currencies, open_rows):
    from app import table_archive
    raw = cn_member(currencies)
    booked, waiting = currency_held(raw)
    assert len(waiting) == open_rows and len(booked) == len(currencies) - open_rows
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as package:
        package.writestr("synthetic-a.csv", raw)
        package.writestr("synthetic-b.csv", cn_member(["CNY"] * 3))  # one member proves nothing for another
    plan = table_archive.parse(stream)
    assert [r["source_row"] for r in plan["records"] if r["reason_code"] == "invalid_currency"] == waiting


def test_v3_a_later_region_proves_nothing_for_an_earlier_one():
    regions = [["CN"] * 30, ["CNY"] * 5 + ["CN"] * 25, ["CN"] * 10]
    lines = [line for part in regions for line in cn_member(part).decode().splitlines()]
    assert currency_held(("\n".join(lines) + "\n").encode())[1] == [*range(2, 32), *range(64, 74)]
    # Nor where the second heading leaves its currency cell blank.
    lines = lines[:62]
    lines[31] = lines[31].replace("交易币种", "")
    assert set(range(2, 32)) <= set(currency_held(("\n".join(lines) + "\n").encode())[1])


@pytest.mark.parametrize("heading", ["账户币种", "结算币种", "币种名称", "原币种", "币种说明"])
def test_v3_cn_yields_to_another_currency_column_and_to_a_preamble_like_a_blank_cell(heading):
    def beside(value, cell):
        lines = cn_table(["CNY"] * 5, n=30).decode().splitlines()
        body = [f"{line.replace(',CN,', f',{cell},')},{value if n > 5 else ''}" for n, line in enumerate(lines[1:], 1)]
        return ("\n".join([lines[0] + "," + heading, *body]) + "\n").encode()
    states = [[(r["source_row"], r["disposition"]) for r in table_import.parse(beside("USD", cell), suffix=".csv")["records"]]
              for cell in ("CN", "")]
    assert states[0] == states[1] and sum(state == "accepted" for _, state in states[0]) == 5
    preamble = "币种：156/840\n".encode()
    assert len(table_import.parse(preamble + cn_table(["CNY"] * 5, n=30), suffix=".csv")["rows"]) == 5
