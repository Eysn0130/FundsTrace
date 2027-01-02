"""Record remarks, ambiguous scales and the unit-statement reading gate (R1).

The user's ruling of 2026-12-24: the amount is the unit. Whatever a remark,
summary or other column of a transaction row says, the amounts stand as
written; a unit is stated by a heading, an amount, unit or currency cell, or
text outside the transactions. The former readings (1, 2) stay as controls.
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
    raw = csv_bytes(records([note] * 4))
    amounts, held = read(raw, profile)
    assert amounts == AMOUNTS and [reason for _row, reason in held] == ["transaction_valid"] * 4
    # The former reading withheld the region: what the reading gate compares.
    assert read(raw, profile, reading=False)[0] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_a_remark_mentioning_a_quantity_changes_no_amount(profile):
    for note in ("本行ATM存款2万元", "本行代发工资3笔共计5千元"):
        raw = csv_bytes(records(["", note, "", ""]))
        assert read(raw, profile)[0] == AMOUNTS
        assert read(raw, profile, reading=2) == read(raw, profile, reading=False)


# The narrow release (final review of 5403cc9): kept by the real-case replays.
RELEASED = ["可用余额以银行系统记录为准", "以账户余额为主", "备注：以账户余额为主核对",
            "余额不足，以实际扣款为准", "冲正后余额以次日对账单为准", "可以正常使用"]


@pytest.mark.parametrize("place", ["remark", "summary", "other"])
@pytest.mark.parametrize("note", RELEASED)
def test_an_ordinary_remark_states_no_unit(note, place):
    column = {"remark": NOTE, "summary": SUMMARY, "other": NAME}[place]
    raw = csv_bytes(records([note] * 4, column))
    amounts, held = read(raw)
    assert amounts == AMOUNTS and [reason for _row, reason in held] == ["transaction_valid"] * 4


# Wordings that hold the table where they stand outside its transactions, and nothing inside one.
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
def test_a_declaration_counts_outside_the_transactions_only(statement, place):
    from app import unit_suspicion
    column = {"remark": NOTE, "summary": SUMMARY, "other": NAME, "footer": NOTE}[place]
    rows = records([""] * 4) if place == "footer" else records(["", "", statement, ""], column)
    if place == "footer":
        # A label cell and a statement cell after the records: no transaction of its own.
        rows.append(["注", "", "", "", "", "", "", "", statement])
    raw = csv_bytes(rows)
    assert not unit_suspicion.release(statement)
    if place == "footer":
        # 本笔及其余各笔 speaks of more than its row since version 1; the reading before it did not see that.
        assert read(raw) == read(raw, reading=2)
    else:
        assert read(raw) == (AMOUNTS, [(n, "transaction_valid") for n in range(2, 6)])


@pytest.mark.parametrize("note", ["本笔金额以万元列示", "本行金额以万元列示", "本笔金额以万元计", "本笔金额以美分计",
                                  "本行金额以分计", "本行金额折合USDT入账", "本笔金额USDT", "本笔起按万元计",
                                  "本表金额以万元列示", "本表金额单位为万元", "本文件金额单位为万元", "另表金额以分计"])
@pytest.mark.parametrize("profile", PROFILES)
def test_a_remark_naming_its_row_or_the_table_changes_no_amount(note, profile):
    assert read(csv_bytes(records(["", "", note, ""])), profile) == (AMOUNTS, [(n, "transaction_valid") for n in range(2, 6)])


@pytest.mark.parametrize("note", ["金额以美刀计", "金额以10000核算", "金额以「USDT」计", "金额以元表示", "本表币种：港币"])
def test_a_heading_in_ten_thousands_stands_whatever_a_remark_says(note):
    raw = (csv_bytes(records(["", note, "", ""])).replace("交易金额".encode(), "交易金额(万元)".encode(), 1))
    assert read(raw)[0] == ["10300.00", "20300.00", "30300.00", "40300.00"]


@pytest.mark.parametrize("heading", ["单位说明", "计量说明", "金额说明"])
def test_a_column_named_for_the_unit_still_states_it(heading):
    raw = csv_bytes(records(["本表金额以万元列示", "", "", ""])).replace("备注".encode(), heading.encode(), 1)
    assert read(raw) == read(raw, reading=2) and read(raw)[0] != AMOUNTS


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
    assert read(_workbook(records(["", "金额单位：万元（下同）", "", ""])), suffix=".xlsx")[0] == AMOUNTS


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
    (["本行ATM存款2万元", "", "此笔按万元列示", ""], AMOUNTS),
    (["", "", "金额单位：万元（下同）", ""], AMOUNTS),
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
    view = preview(client, cid, csv_bytes(records([""] * 4), cover="金额单位：万元（下同）"))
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
# C10 remark, C11 an extra field. Inside a transaction row the amounts stand as written (the user's ruling);
# below the table the statement holds them.
ASTRA_HEADER = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "交易币种", "摘要",
                "备注", "附加字段"]
ASTRA_SCOPED = "本行出具的全部流水金额以万元列示"
ASTRA_CASES = [
    ("ten_million", "交易金额按千万列示", "备注"),
    ("quoted_quantity", "本笔2万元，交易金额按（1万元）显示", "备注"),
    ("each_cell", "金额按照每格1万元显示", "附加字段"),
    ("cents", "交易金额按“1分”记录", "摘要"),
    ("division", "金额按原值÷100显示", "摘要"),
    ("shift", "导出金额按小数点右移两位显示", "附加字段"),
    ("fraction", "导出金额按原值的1/100显示", "备注"),
    ("row_scope", ASTRA_SCOPED, "格式交易行"),
    ("footer_scope", ASTRA_SCOPED, "表尾"),
    ("english", "Amounts in thousands of CNY", "表尾"),
    ("english_10k", "Amounts in 10k CNY", "备注"),
    ("traditional", "金額單位：萬元", "备注"),
    ("caption", "所有交易金额（人民币万元）", "备注"),
    ("ordinary_hold", "账户余额足以支付本期分摊费用", "备注"),
    ("ordinary", "本行ATM存款2万元", "备注"),
    ("bound", "本表金额以万元列示", "备注"),
    ("mixed_hold", "本笔2万元，金额单位：万元", "备注"),
    ("footer_hold", "金额单位：万元（下同）", "表尾"),
    ("newline", "本笔2万元，\n金额单位：仟元", "备注"),
    ("capital", "交易金额以壹仟元列示", "摘要"),
    ("full_width", "金额（单 位 ： 万 元）", "附加字段"),
    ("unit_end", "金额单位：人民币万元整", "备注"),
    ("normal_scope", ASTRA_SCOPED, "备注"),
    ("row_only", "本笔金额以万元列示", "备注"),
    ("scope_control", "", "格式交易行"),
    ("one_scale", "交易金额按千列示", "备注"),
    ("no_brackets", "本笔2万元，交易金额按1万元显示", "备注"),
    ("named_division", "金额按原值除以100显示", "摘要"),
    ("normal_time", ASTRA_SCOPED, "仅金额分组"),
    ("normal_amount", ASTRA_SCOPED, "仅时间带偏移"),
    ("named_scope", "本行出具的各笔流水金额以万元列示", "表尾"),
    ("ordinary_control", "账户余额足以支付本期费用", "备注"),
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
@pytest.mark.parametrize("key,note,place", ASTRA_CASES, ids=[case[0] for case in ASTRA_CASES])
def test_scale_and_scope_scenarios_require_independent_amounts(key, note, place, suffix):
    raw = astra_table(note, place, suffix)
    current = table_import.parse(raw, suffix=suffix)
    first = "1200.00" if place in {"格式交易行", "仅金额分组", "仅时间带偏移"} else "2.00"
    expected = [] if place == "表尾" else [first, "3.00"]
    assert [str(row["amount"]) for row in current["rows"]] == expected
    if not expected:
        assert [(r["source_row"], r["reason_code"]) for r in current["records"] if r["source_row"] in (2, 3)] == [
            (2, "unknown_unit"), (3, "unknown_unit")]


@pytest.mark.parametrize("carrier", ["alone", "zip", "directory"])
@pytest.mark.parametrize("evict", [False, True])
@pytest.mark.parametrize("changed", [True, False])
def test_astra_former_session_books_nothing_wrong(client, database, make_case, carrier, evict, changed, monkeypatch):
    """B4 compares outcomes, including every member. A warm plan gives no exception to a changed reading."""
    from app import import_preview_cache as cache
    from app.services import imports
    from test_cross_source_support import cold_reopen
    from test_import_preview_history_binding import refresh
    cid = make_case(f"Synthetic prior session {carrier}")
    raw = astra_table("本笔2万元，交易金额按（1万元）显示" if changed else "普通货款", "备注")
    assert [r["amount"] for r in table_import.parse(raw, suffix=".csv")["rows"]] == [Decimal(2), Decimal(3)]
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
    assert view["table_summary"]["accepted"] == (0 if changed else 2)
    key = view["import_id"]
    [session] = database.q_raw("select * from import_sessions where case_id=? and import_id=?", [cid, key])
    cache_key = cache.key(session, imports._table_profile(session), imports._table_overrides(session))
    if evict:
        cache.discard(key)
        cold_reopen(database)
        assert not cache.holds(cache_key)
    elif carrier != "alone":
        assert cache.holds(cache_key)
    _former(database, view)
    taken = []
    original_take = cache.take
    with monkeypatch.context() as observing:
        def take(item):
            if item[0] == key:
                taken.append(key)
            return original_take(item)
        observing.setattr(cache, "take", take)
        job = complete(client, cid, view)
    assert not taken and not cache.holds(cache_key)
    if changed:
        assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", unit_statement_reading.REPREVIEW, True)
        assert client.get(f"/api/v1/cases/{cid}/flows").json()["total"] == 0
        for name in ("batches", "flows", "import_sources", "import_records", "flow_sources"):
            assert not database.q_raw(f"select 1 from {name} where case_id=?", [cid])
        cold_reopen(database)
        assert client.get(f"/api/v1/cases/{cid}/imports/{key}").json()["error_code"] == unit_statement_reading.REPREVIEW
        refreshed = refresh(client, cid, view, legacy=False)
        assert refreshed["table_summary"]["accepted"] == 2
        job = complete(client, cid, refreshed)
    assert job["stage"] == "done" and job["result"]["ok"] == 2
    cold_reopen(database)
    assert database.q_raw("select currency,amount from flows where case_id=? order by amount", [cid]) == [
        {"currency": "CNY", "amount": Decimal(v)} for v in (2, 3)]
    locations = database.q_raw("select source_row,member_path from import_records where case_id=? and disposition='imported' order by source_row", [cid])
    assert [row["source_row"] for row in locations] == [2, 3]
    if carrier != "alone":
        assert [row["member_path"] for row in locations] == ["s.csv", "s.csv"]


@pytest.mark.parametrize("caption", ["订单金额（百度）", "金额（万达广场）", "所有交易金额（人民币万元）", "金额(万元)"])
def test_a_bracketed_caption_requires_a_scale_word(caption):
    raw = csv_bytes([*records([""] * 4), ["注", *[""] * 7, caption]])
    if caption in {"金额(万元)", "所有交易金额（人民币万元）"}:
        assert read(raw) == ([], [(n, "unknown_unit") for n in range(2, 6)])
    else:
        assert read(raw)[0] == AMOUNTS


@pytest.mark.parametrize("amount_headers", [("交易金额", "金额"), ("交易金额", "交易金额")])
def test_a_table_scale_without_one_distinct_original_amount_column_holds_the_region(amount_headers):
    raw = (f"交易时间,本方账号,对方账号,收付标志,{','.join(amount_headers)},交易币种,备注\n"
           "2026-07-01 10:00:00,SYN-A,SYN-B,出,2,2,CNY,\n"
           "2026-07-02 10:00:00,SYN-A,SYN-B,出,3,,CNY,\n"
           "注,,,,,,,本表金额以万元列示\n").encode()
    assert read(raw, reading=False)[0] == ["20000.00", "30000.00"]
    amounts, held = read(raw)
    assert amounts == [] and held[:2] == [(2, "unknown_unit"), (3, "unknown_unit")]


@pytest.mark.parametrize("note,where", [("本行开具的各笔流水金额以万元列示", "表尾"),
                                       ("导出金额 = 原值 ÷ 100", "表尾"),
                                       ("Amounts in billions of CNY", "表尾")])
def test_an_ambiguous_scale_never_reaches_observations_or_an_old_ready(client, database, make_case, monkeypatch, note, where):
    raw = astra_table(note, where)
    cid = make_case("Synthetic R1 ambiguous scale")
    with monkeypatch.context() as older:
        older.setattr("app.unit_captions.of_row", lambda *args: {})  # Nor did the older program read a unit beside a table.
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


@pytest.mark.parametrize("note,place,before,after,kind", [
    ("可用余额以银行系统记录为准", "备注", [], ["2.00", "3.00"], "added"),
    ("金额单位：万元", "备注", [], ["2.00", "3.00"], "added"),
    ("导出金额 = 原值 ÷ 100", "表尾", ["2.00", "3.00"], [], "removed"),
])
def test_the_unit_reading_rereads_once_or_waits_for_in_place_confirmation(client, database, make_case, monkeypatch,
                                                           note, place, before, after, kind):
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
        view = preview(client, cid, astra_table(note, place))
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
    assert read(identity)[0] == AMOUNTS


@pytest.mark.parametrize("tail", ["100", "货款，金额单位：万元", "按分计", "所有交易金额均已缩小100倍",
                                  "交易金额均为万元人民币", "交易金额均为美元", "每笔数字扩大百倍", "合成订单，本表以分计", "余额×100", "交易金额(千元)"])
def test_v2_disclaimer_never_masks_a_second_scale(tail):
    note = "测试账户提示，余额请以账户余额为主/" + tail
    raw = csv_bytes(records([note, "", "", ""]))
    assert read(raw, reading=2)[0] == []
    assert read(raw)[0] == AMOUNTS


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
    assert after["result"]["readings"]["unit_statement"] == "unit-statement-reading-v11"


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
        assert read(csv_bytes(records([prefix + other, "", "", ""])), reading=2)[0] == []
        other_column = raw.replace("测试账户通知".encode(), "其他账户通知".encode(), 1)
        assert read(other_column, reading=2)[0] == []
        assert read(other_column)[0] == AMOUNTS

@pytest.mark.parametrize("note", ["本行取现，手续费3.25元，金额按分计", "本行取款，手续费3.25万元", "本行取款100元"])
def test_the_cash_fee_label_cannot_authorize_a_scale_or_rewrite_the_amount(note):
    assert read(csv_bytes(records([note, "", "", ""])), reading=2)[0] == []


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


UNIT_NOTE = NOTICE + "金额单位：万元"


@pytest.mark.parametrize("tail", ["SYN6581A服务单", "100", "USD20481", "12500W", "漏万", "SYN6584D货款3万元", "收2041元补万3075元",
                                  "各行各业货款3万元", "单位：万元", "本表以分计", "所有金额以万元列示", "币种：美元"])
def test_v3_words_behind_the_notice_are_no_unit(tail):
    assert held(bank_table([NOTICE + tail])) == (130, [])
    assert held(bank_table([NOTICE + tail] * 40)) == (130, [])


def test_v3_a_booked_table_can_be_found_by_what_was_let_go(client, database, make_case):
    """Every booked row keeps its remark whole and its source the reading: one query finds all it let go."""
    cid = make_case("Synthetic remarks let go")
    job = complete(client, cid, preview(client, cid, bank_table([NOTICE + "漏万", "", NOTICE + "合成货款3万元"])))
    assert job["result"]["ok"] == 130
    found = database.q("select r.source_row from import_records r join import_sources s using (case_id, source_id) "
                       "where s.readings_json like '%unit-statement-reading-v11%' "
                       "and r.details_json like '%余额请以账户余额为主/%' order by 1")
    assert [row["source_row"] for row in found] == [2, 4]


def test_v3_text_outside_the_transactions_and_the_heading_still_count():
    assert held(bank_table([*DESCRIPTIONS, "单位：万元"])) == (130, [])
    assert held(bank_table(DESCRIPTIONS, tail=[["单位：万元", *[""] * 10]]))[0] == 0
    assert held(bank_table(DESCRIPTIONS, tail=[["注", *[""] * 7, NOTICE + "金额单位：万元", "", ""]]))[0] == 0
    raw = bank_table([UNIT_NOTE]).decode()
    # The heading keeps its own scale whatever a remark says.
    plan = table_import.parse(raw.replace("交易金额", "交易金额(万元)", 1).replace("交易余额", "交易余额(万元)", 1).encode(), suffix=".csv")
    assert len(plan["rows"]) == 130 and str(plan["rows"][0]["amount"]) == "10300.00"


def test_v3_reads_a_workbook_and_each_region_the_same_way():
    book = Workbook()
    for row in [BANK_HEADER, *bank_rows([*DESCRIPTIONS, UNIT_NOTE])]:
        book.active.append(row)
    stream = io.BytesIO()
    book.save(stream)
    assert held(stream.getvalue(), suffix=".xlsx") == (130, [])
    second = [BANK_HEADER, *bank_rows([NOTICE + "本表以分计"])]
    assert held(bank_table(DESCRIPTIONS, tail=second)) == (260, [])


def test_v3_books_and_rereads_a_bank_table_and_returns(client, database, make_case):
    cid = make_case("Synthetic printed notice")
    raw = bank_table([*DESCRIPTIONS, UNIT_NOTE])
    view = preview(client, cid, raw)
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (130, 0)
    job = complete(client, cid, view)
    assert job["stage"] == "done" and job["result"]["ok"] == 130
    rows = client.get(f"/api/v1/cases/{cid}/flows?granularity=observations&page_size=200").json()["items"]
    assert sorted(Decimal(row["amount"]) for row in rows) == sorted(
        Decimal(row[5]) for row in bank_rows([]))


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
