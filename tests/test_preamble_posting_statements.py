"""A cover line withholds postings only when it states their effect.

Counterexample kept from the earlier reader: a cover line saying the listed
amounts are only application amounts, or that the bank refused the payments,
was ignored and the rows were booked as real money. Those statements still
withhold every row beneath them. A cover line that merely names the table or
a bank (a column title of a neighbouring table, a page count, a column-role
caption) states nothing about a posting and no longer withholds anything.
"""
import io
import zipfile
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app import table_archive, table_import

HEADER = "交易时间,本方账号,对方账号,收付标志,交易金额,交易币种"
ROW = "2026-07-03 16:18:19,SYN-BOOK,SYN-PEER,入,1.03,CNY"


def read(cover, **options):
    raw = "\n".join((cover, HEADER, ROW, "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE, **options)
    [posting] = [record for record in plan["records"] if record["source_row"] == 3]
    return [str(row["amount"]) for row in plan["rows"]], posting["disposition"], posting["reason_code"]


@pytest.mark.parametrize("cover", [
    "本表所列金额仅为申请金额",
    "本表各笔均被银行拒付",
    "开户银行已拒绝本笔付款",
    "资金收付尚未确认",
])
def test_cover_statement_about_posting_effect_withholds_the_rows(cover):
    assert read(cover) == (["1.03"], "accepted", "transaction_valid")  # the earlier reader booked it
    assert read(cover, _ordinary_source_posting=True) == ([], "unresolved", "unknown_status")


@pytest.mark.parametrize("cover", [
    "开户银行网点",
    "本表共一页",
    "仅适用于本表区下列逐笔流水：过账位置是每笔款项实际入账或支出的本方账户",
])
def test_cover_line_naming_a_table_or_bank_does_not_withhold_the_rows(cover):
    assert read(cover, _ordinary_source_posting=True) == (["1.03"], "accepted", "transaction_valid")



def read_note(note, heading="摘要"):
    raw = "\n".join((HEADER + "," + heading, f"{ROW},{note}", "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                              _ordinary_source_posting=True)
    [posting] = plan["records"]
    return [str(row["amount"]) for row in plan["rows"]], posting["disposition"], posting["reason_code"]


@pytest.mark.parametrize("note,held", [
    ("银行已拒付", ("unresolved", "unknown_status")), ("未入账", ("unresolved", "unknown_status")),
    ("本笔交易失败", ("unresolved", "unknown_status")),
    ("本笔金额仅为申请金额", ("non_transaction", "failed_transaction")),
    # A whole cell that is only a failure literal is this row's outcome.
    ("交易失败", ("unresolved", "unknown_status")), ("失败", ("unresolved", "unknown_status")),
    ("支付失败", ("unresolved", "unknown_status")), ("不成功", ("unresolved", "unknown_status")),
    # Said of this row, these outcomes withhold its posting.
    ("本笔已撤销", ("unresolved", "unknown_status")), ("本笔交易不成功", ("unresolved", "unknown_status")),
    ("本笔未到账", ("unresolved", "unknown_status")), ("本笔作废", ("unresolved", "unknown_status")),
])
def test_summary_stating_a_posting_effect_withholds_its_row(note, held):
    assert read_note(note) == ([], *held)


@pytest.mark.parametrize("heading", ["备注", "交易效力说明"])
def test_failure_literal_in_any_remark_column_withholds_its_row(heading):
    assert read_note("失败", heading) == ([], "unresolved", "unknown_status")


@pytest.mark.parametrize("note", [
    "开户行代发工资", "支付机构代扣", "本次还款", "本笔为工资", "本表取款表示本方收入", "代付失败退回",
    # A summary that reports acceptance or processing is not a refusal. A
    # status column with the same words is read by the status reader below.
    "银行已受理", "处理中",
])
def test_summary_naming_a_bank_row_or_table_does_not_withhold_its_row(note):
    assert read_note(note) == (["1.03"], "accepted", "transaction_valid")


@pytest.mark.parametrize("status", ["银行已受理", "处理中"])
def test_status_column_reporting_acceptance_or_processing_is_not_booked(status):
    raw = "\n".join((HEADER + ",交易状态", f"{ROW},{status}", "")).encode()
    plan = table_import.parse(raw, suffix=".csv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                              _ordinary_source_posting=True)
    [posting] = plan["records"]
    assert plan["rows"] == [] and (posting["disposition"], posting["reason_code"]) == ("unresolved", "unknown_status")


@pytest.mark.parametrize("cover", ["失败交易明细", "未成功交易清单"])
def test_cover_line_titling_failed_transactions_withholds_the_rows(cover):
    assert read(cover, _ordinary_source_posting=True)[0] == []


def test_cover_line_stating_the_table_lists_applications_withholds_the_rows():
    assert read("本表所列均为申请") == (["1.03"], "accepted", "transaction_valid")  # the earlier reader booked it
    assert read("本表所列均为申请", _ordinary_source_posting=True) == ([], "unresolved", "unknown_status")


RUNNING = "GW202607031618R4287X7-合成支付-合成商户"


def ledger(notes, *, still=(), blank=(), first=0, newest_first=False, turned=False, balances=True):
    """One account; row i carries ``notes`` where given. A row in ``still`` leaves the balance where it was."""
    rows, balance = [], Decimal("900.00")
    for i in range(12):
        amount = Decimal(i + 1) + Decimal("0.07")
        if i not in still:
            balance += amount if (i % 2 == 0) != turned else -amount
        rows.append([f"2026-07-{i + 1:02} 10:00:00", "SYN-BOOK", "SYN-PEER", "入" if i % 2 == 0 else "出", str(amount), "CNY",
                     "01", notes.get(i, ""), "" if i in blank else str(balance)])
    rows = rows[first:]
    head = [*HEADER.split(","), "交易状态代码", "摘要", "交易余额"]
    table = [head, *(rows[::-1] if newest_first else rows)]
    return table if balances else [row[:-1] for row in table]


def outcome(table, carrier="csv"):
    raw = "\n".join(map(",".join, table)).encode() + b"\n"
    if carrier == "zip":
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as package:
            package.writestr("synthetic.csv", raw)
        plan = table_archive.parse(stream, ordinary_source_posting=True)
    elif carrier == "xlsx":
        book = Workbook()
        for row in ledger({}):
            book.active.append(row)
        sheet = book.create_sheet("合成二")
        for row in table:
            sheet.append(row)
        stream = io.BytesIO()
        book.save(stream)
        plan = table_import.parse(stream.getvalue(), suffix=".xlsx", _ordinary_source_posting=True)
    else:
        plan = table_import.parse(raw, suffix=".csv", _ordinary_source_posting=True)
    return [r["source_row"] for r in plan["records"] if r["reason_code"] == "unknown_status"]


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
def test_a_number_inside_a_running_text_is_no_place_in_the_table(carrier):
    assert outcome(ledger({4: RUNNING, 7: RUNNING + "\t"}), carrier) == []
    # The same text on a row whose balance did not move says too little.
    assert outcome(ledger({4: RUNNING, 7: RUNNING}, still={7}), carrier) == [9]


def test_a_running_text_needs_its_rows_balance_where_the_table_prints_one():
    every = {i: RUNNING for i in range(1, 12)}
    assert outcome(ledger(every)) == outcome(ledger(every, newest_first=True)) == []
    assert outcome(ledger(every, turned=True)) == []  # a debt runs the other way
    assert outcome(ledger({4: RUNNING}, blank={4})) == [6]
    assert outcome(ledger({0: RUNNING}, still={0})) == [2]
    assert outcome(ledger({4: RUNNING}, balances=False)) == []


@pytest.mark.parametrize("word", """拒付 未入账 失败 不成功 撤销 已撤 冲正 退回 退款 退票 申请 预授权 取消 作废 待核 处理中 受理 异常 止付 挂账 冻结
未到账 未扣款 差错 调账 抹账 补记 重复 中止 驳回 见原笔 同上 原交易 无效 关闭 failed REVERSAL cancelled refund pending void""".split())
def test_a_running_text_with_any_word_on_its_outcome_still_waits(word):
    for note in (RUNNING + word, RUNNING + "-" + word, word + " " + RUNNING):
        assert outcome(ledger({4: note})) == [6]


@pytest.mark.parametrize("note", ["SYNR12 合成商户", "AR3的合成商户", "单号GWR42合成", RUNNING + "?", RUNNING + "※"])
def test_a_short_number_or_an_unreadable_mark_still_waits(note):
    assert outcome(ledger({4: note})) == [6]
