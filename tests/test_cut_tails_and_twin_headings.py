"""F86 (table-structure-reading-v15): small statements that were left out whole.

A last record that lost only its blank tail, an own account headed 客户帐号 beside
split amounts, a counterparty written by two accounts, codes no rule can read, and
one time written to the minute and to the second. All data is synthetic; the
expected money is computed by hand from the rows.
"""
import io
from itertools import count
import json
import time

from openpyxl import Workbook

import pytest

from app import table_import, table_structure_reading
from app.services import imports, upgrade_reread
from test_automatic_table_import import preview
from test_short_tab_prefix import CASES, cut_case, encoded, split_clock
from test_upgrade_reread import revert_current, status

_CASES = count(1)
OWN = "10010000000000000018"
CARD = "6222000000000000018"
A_HEAD = ["客户帐号", "交易日期", "借方发生额", "贷方发生额", "对方账户", "对方户名", "摘要描述", ""]
A_ROWS = [[OWN, "2024-01-03", "0.00", "1200.00", "20010000000000000026", "合成甲", "转存", ""],
          [OWN, "2024-01-04", "300.50", "0.00", "", "", "消费", ""],
          [OWN, "2024-01-05", "0.00", "88.20", "30010000000000000000000034", "合成乙", "汇入", ""],
          [OWN, "2024-01-06", "45.00", "0.00", "", "", "费用", ""]]
A_MONEY = {("in", "1200.00"), ("out", "300.50"), ("in", "88.20"), ("out", "45.00")}
C_HEAD = ("客户账号 客户名称 交易日期 借方发生额 贷方发生额 存款账户余额 存款积数 摘要代码 摘要名称 交易备注 对方记账账号 对方记账账号名 "
          "对方记账行号 币种代码 钞汇代码 对方交易账号 对方交易账号名 对方支付行号 对方交易行名").split() + [""]
D_HEAD = ("明细序号 账号 账户类型 交易日期 交易时间 交易机构 交易柜员 交易码 交易金额 借贷标记 贷方发生额 借方发生额 现转标记 账户余额 凭证代号 "
          "凭证种类 单式凭证使用状态 时间戳 机构代号 授权柜员 柜员流水号 摘要代码 冲补标志 记录状态 交易备注 交易渠道 使用账号 交易方式 代理人 "
          "代理人证件类型 代理人证件号码 交易对手 交易对手开户行 备注").split()
E_HEAD = ("交易日期 交易时间 交易时间 明细号 交易账号 摘要 借方发生额 贷方发生额 账户余额 交易机构号 交易机构名称 对方账号 对方户名 对方行号 "
          "对方行名 柜员号 交易流水号 交易渠道 交易备注").split()


def c_row(day, out, into, balance, booked, traded, *, booked_name="", traded_name=""):
    return [OWN, "合成本人", day, out, into, balance, "0.00", "1001", "转账", "", booked, booked_name, "102100099996", "156",
            "钞", traded, traded_name, "102100099996", "", ""]


C_ROWS = [c_row("20240103", "0.00", "1200.00", "1200.00", "622200000000001", "6222000000000026", traded_name="合成甲"),
          c_row("20240104", "300.50", "0.00", "899.50", "6222000000000034", ""),
          c_row("20240105", "0.00", "100.50", "1000.00", "6222000000000000042", "6222000000000042"),
          c_row("20240106", "45.00", "0.00", "955.00", "622200000000005", "")]
MONEY = {("in", "1200.00"), ("out", "300.50"), ("in", "100.50"), ("out", "45.00")}


def d_row(number, day, amount, flag, into, out, balance, *, reversal="0", state="0"):
    return [str(number), CARD, "活期", day, "10:11:12", "0101", "T01", "1001", amount, flag, into, out, "1", balance, "", "", "0",
            "20240103101112", "0101", "", "202401030000001", "101", reversal, state, "", "柜面", CARD, "现金", *[""] * 6]


D_ROWS = [d_row(1, "2024-01-03", "1200.00", "2", "1200.00", "0", "1200.00"), d_row(2, "2024-01-04", "300.50", "1", "0", "300.50", "899.50"),
          d_row(3, "2024-01-05", "100.50", "2", "100.50", "0", "1000.00"), d_row(4, "2024-01-06", "45.00", "1", "0", "45.00", "955.00")]


def e_row(day, clock, minute, number, out, into, balance):
    return [day, clock, minute, str(number), CARD, "转账", out, into, balance, "0101", "合成支行", "6222000000000000026", "合成甲",
            "102100099996", "合成银行", "T01", f"ABCD00000000000000{number}", "网银", ""]


E_ROWS = [e_row("2024-01-03", "10:11:12", "2024/1/03 10:11", 1, "0.00", "1200.00", "1200.00"),
          e_row("2024-01-04", "11:11:12", "2024/1/04 11:11", 2, "300.50", "0.00", "899.50"),
          e_row("2024-01-05", "09:11:12", "2024/1/05 9:11", 3, "0.00", "100.50", "1000.00"),
          e_row("2024-01-06", "13:11:00", "2024/1/06 13:11", 4, "45.00", "0.00", "955.00")]


def tsv(*rows, cut=0, end="\n", sep="\t"):
    body = [sep.join(row) for row in rows]
    if cut:
        assert body[-1].endswith(sep * cut)
        body[-1] = body[-1][:-cut]
    return ("\n".join(body) + end).encode()


def booked(client, case, view):
    """{(side, amount): flow} of the committed rows."""
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    base = f"/api/v1/cases/{case}"
    response = client.post(f"{base}/imports/{view['import_id']}/commit", json=body)
    assert response.status_code < 300, response.text
    for _ in range(600):
        job = client.get(f"{base}/imports/{view['import_id']}").json()
        if job["stage"] in {"done", "failed"}:
            break
        time.sleep(0.05)
    assert job["stage"] == "done", job
    flows = client.get(f"{base}/flows?granularity=observations").json()["items"]
    own = {OWN, CARD}
    found = {("in" if flow["payee_account"] in own else "out", flow["amount"]): flow for flow in flows}
    assert len(found) == len(flows)
    return found


def read(client, make_case, content, name="小表.tsv"):
    case = make_case(f"合成{next(_CASES)}")
    view = preview(client, case, content, name)
    return view["table_summary"], case, view


def held(summary):
    return {(row["source_row"], row["reason_code"]) for row in summary["unresolved_examples"]}


@pytest.mark.parametrize("head,rows,cut,money", [
    (A_HEAD, A_ROWS, 1, A_MONEY), (A_HEAD, A_ROWS, 0, A_MONEY), (C_HEAD, C_ROWS, 2, MONEY), (C_HEAD, C_ROWS, 0, MONEY),
    (D_HEAD, D_ROWS, 6, MONEY), (D_HEAD, D_ROWS, 0, MONEY), (E_HEAD, E_ROWS, 0, MONEY)])
@pytest.mark.parametrize("end", ["\n", ""])
def test_each_small_statement_is_booked_whole(client, make_case, head, rows, cut, money, end):
    summary, case, view = read(client, make_case, tsv(head, *rows, cut=cut, end=end))
    assert (summary["accepted"], summary["unresolved"]) == (4, 0), summary["reason_counts"]
    assert set(booked(client, case, view)) == money


def test_a_workbook_reads_the_same_headings(client, make_case):
    for head, rows, money in ((A_HEAD, A_ROWS, A_MONEY), (C_HEAD, C_ROWS, MONEY), (E_HEAD, E_ROWS, MONEY)):
        book, stream = Workbook(), io.BytesIO()
        for row in (head, *rows):
            book.active.append(row)
        book.save(stream)
        summary, case, view = read(client, make_case, stream.getvalue(), "小表.xlsx")
        assert summary["accepted"] == 4, summary["reason_counts"]
        assert set(booked(client, case, view)) == money


@pytest.mark.parametrize("case", ["", *CASES])
def test_a_cut_table_is_read_as_the_table_it_was_cut_from(case):
    rows, delimiter = cut_case(case)
    whole = [*rows[:-1], rows[-1] + [""] * (len(rows[0]) - len(rows[-1]))]

    def plan(table):
        read = table_import.parse(encoded(table, delimiter), suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True,
                                  _ordinary_source_posting=True, _structure_reading=True, _amount_sign=True)
        return ([(record["source_row"], record["reason_code"]) for record in read["records"]],
                [{field: row.get(field) for field in table_import.FLOW_FIELDS} for row in read["rows"]])
    (reasons, flows), (expected, booked_rows) = plan(rows), plan(whole)
    if case == "misaligned_tail":
        # A cell is missing in its middle: neither table books that record.
        assert (reasons.pop(), expected.pop()) == ((5, "row_width"), (5, "invalid_direction"))
    assert reasons == expected and flows == booked_rows


def test_a_cut_member_of_an_archive_is_read_alike(client, make_case):
    from test_folder_evidence import preview as folder_preview

    view = folder_preview(client, make_case("合成目录"), [("合成.csv", encoded(split_clock()))], zipped=True, scope_bank=None)
    assert view["table_summary"]["accepted"] == 4


def test_a_last_record_short_of_more_than_its_blank_end_is_not_guessed(client, make_case):
    # A stripped end is a written cell. What the rows above write at their end is simply not written here.
    blank = [*A_ROWS[:-1], [*A_ROWS[-1][:6], "", ""]]
    noted = [[*row[:7], "备考"] for row in A_ROWS[:-1]] + [A_ROWS[-1]]
    summary, *_ = read(client, make_case, tsv(A_HEAD, *blank, cut=1))
    assert summary["accepted"] == 3 and held(summary) == {(5, "row_width")}
    assert read(client, make_case, tsv(A_HEAD, *noted, cut=1))[0]["accepted"] == 4


SHIFTED = [
    # The amount is missing and the balance stands in its place.
    ("客户账号|交易日期|收付标志|交易金额|交易余额|对方账号|对方户名|摘要", [
        f"{OWN}|2024-01-03|进|1200.00|1200.00|20010000000000000026|合成甲|转存", f"{OWN}|2024-01-04|出|300.50|899.50|||消费",
        f"{OWN}|2024-01-05|进|100.50|1000.00|20010000000000000026|合成乙|汇入", f"{OWN}|2024-01-06|出|955.00|||费用"]),
    # The blank expense is missing and the income stands in its place.
    ("客户账号|交易日期|借方发生额|贷方发生额|对方账号|对方户名|摘要", [
        f"{OWN}|2024-01-03||1200.00|20010000000000000026|合成甲|转存", f"{OWN}|2024-01-04|300.50||||消费",
        f"{OWN}|2024-01-05|88.20||20010000000000000026|合成乙|汇入", f"{OWN}|2024-01-06|45.00|||费用"]),
]


@pytest.mark.parametrize("head,rows", SHIFTED)
@pytest.mark.parametrize("extra", ["", "|"])
def test_a_cell_missing_in_the_middle_of_the_last_record_books_no_wrong_money(client, make_case, head, rows, extra):
    content = "\n".join([head + extra, *(row + extra for row in rows)]).replace("|", "\t") + "\n"
    summary, *_ = read(client, make_case, content.encode())
    assert summary["accepted"] == 3 and held(summary) == {(5, "row_width")}


@pytest.mark.parametrize("above", [["第1页"], ["本页合计", "", "", "1500.50"], [OWN, "2024-01-04", "出", "10.00", "", "手续费"]])
@pytest.mark.parametrize("closing", [[], [["合计：3笔"]]])
def test_a_balance_is_not_booked_as_the_amount_that_is_missing(client, make_case, above, closing):
    head = ["本方账号", "交易日期", "收付标志", "交易金额", "账户余额", "摘要", "备注"]
    rows = [[OWN, "2024-01-03", "进", "1200.00", "1200.00", "转存", ""], [OWN, "2024-01-04", "出", "300.50", "899.50", "消费", ""],
            [*above, *[""] * (len(head) - len(above))]]
    kept = 2 + (above[0] == OWN)
    summary, *_ = read(client, make_case, tsv(head, *rows, [OWN, "2024-01-05", "出", "854.50", "", "费用"], *closing))
    assert summary["accepted"] == kept and (5, "row_width") in held(summary)
    summary, *_ = read(client, make_case, tsv(head, *rows, [OWN, "2024-01-05", "出", "45.00", "854.50", "费用"], *closing))
    assert summary["accepted"] == kept + 1


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("end", ["\n", ""])
def test_a_balance_that_goes_on_shows_that_only_the_end_was_lost(client, make_case, newest_first, end):
    # The lost cells are written in other rows; the counterparty is simply not stated in this one.
    head = ["本方账号", "交易日期", "收付标志", "交易金额", "账户余额", "摘要", "对方账号", "对方户名"]
    party = ["20010000000000000026", "合成甲"]
    rows = [["2024-01-03", "进", "1200.00", "1200.00", "转存", *party], ["2024-01-04", "出", "300.50", "899.50", "消费", *party],
            ["2024-01-05", "出", "45.00", "854.50", "费用"]]
    if newest_first:
        rows = [[*row, *[""] * (7 - len(row))] for row in rows[::-1]]
        rows[-1] = rows[-1][:5]
    rows = [[OWN, *row] for row in rows]
    summary, case, view = read(client, make_case, tsv(head, *rows, end=end))
    assert summary["accepted"] == 3
    assert set(booked(client, case, view)) == {("in", "1200.00"), ("out", "300.50"), ("out", "45.00")}
    # Every cell stands where the rows above write its kind: counted though the balance does not go on, and asked about.
    rows[-1][4] = "77.00"
    summary, case, view = read(client, make_case, tsv(head, *rows, end="\n"))
    assert summary["accepted"] == 3 and summary["question_counts"] == {"cut_tail_question": 1}
    assert {("in", "1200.00"), ("out", "45.00")} <= set(booked(client, case, view))
    del rows[-1][3]
    # Words stand where the balance stood: the row waits, whichever of the two checks names the reason.
    assert held(read(client, make_case, tsv(head, *rows, end=end))[0]) == {(4, "ambiguous_region_header")}


PARTY = "20010000000000000026"
MOVED = {
    "another balance to the right": ("本方账号|交易日期|收付标志|交易金额|账户余额|可用余额|摘要", [
        f"{OWN}|2024-01-05|出|45.00|854.50|854.50|费用"], f"{OWN}|2024-01-04|出|899.50|899.50"),
    "a fee before two balances": ("本方账号|交易日期|收付标志|交易金额|手续费|账户余额|可用余额|摘要", [
        f"{OWN}|2024-01-05|出|45.00|0.50|854.50|854.50|费用"], f"{OWN}|2024-01-04|出|0.50|899.50|899.50"),
    "a teller before two balances": ("本方账号|交易日期|收付标志|交易金额|柜员号|账户余额|可用余额|摘要", [
        f"{OWN}|2024-01-05|出|45|10086|854|854|费用"], f"{OWN}|2024-01-04|出|10087|899|899"),
    "split amounts and a fee before two balances": ("本方账号|交易日期|支出|收入|手续费|账户余额|可用余额|摘要", [
        f"{OWN}|2024-01-05|45.00|0.00|0.50|854.50|854.50|费用"], f"{OWN}|2024-01-04|0.00|0.50|899.50|899.50"),
    "a note before the amount and a first balance": ("交易日期|本方账号|收付标志|摘要|交易金额|账户余额|手续费", [
        f"2024-01-03|{OWN}|出|转存|80.71||", f"2024-01-04|{OWN}|出|消费|12.00||"], f"2024-01-05|{OWN}|出|237.35|4681.94"),
    "a note before the amount and a first fee": ("交易日期|本方账号|收付标志|摘要|交易金额|手续费|备注", [
        f"2024-01-03|{OWN}|出|转存|80.71||", f"2024-01-04|{OWN}|出|消费|12.00||"], f"2024-01-05|{OWN}|出|237.35|0.50"),
    "own account right of the balance": ("交易日期|收付标志|交易金额|账户余额|本方账号|对方账号|对方户名|摘要", [
        f"2024-01-03|进|1200.00|1200.00|{OWN}|{PARTY}|合成甲|转存", f"2024-01-04|出|300.50|899.50|{OWN}|{PARTY}|合成甲|消费"],
        f"2024-01-05|出|45.00|854.50|{PARTY}|合成乙|费用"),
    "split amounts right of the balance": ("本方账号|交易日期|账户余额|支出|收入|摘要|备注", [
        f"{OWN}|2024-01-05|899.50|45.00||消费|y", f"{OWN}|2024-01-04|944.50|300.50||消费|y"], f"{OWN}|2024-01-03|1245.00|300.50||利息"),
    "counterparty account": ("本方账号|交易日期|收付标志|交易金额|账户余额|对方账号|对方户名|摘要", [
        f"{OWN}|2024-01-03|进|1200.00|1200.00|{PARTY}|合成甲|转存", f"{OWN}|2024-01-04|出|300.50|899.50|{PARTY}|合成甲|消费"],
        f"{OWN}|2024-01-05|出|45.00|854.50|合成乙|费用"),
    "teller number": ("本方账号|交易日期|收付标志|交易金额|柜员号|摘要|备注", [
        f"{OWN}|2024-01-03|进|1200|10086|转存|", f"{OWN}|2024-01-04|出|300|10087|消费|"], f"{OWN}|2024-01-05|出|10088|费用|季度"),
    "fee beside a teller number": ("本方账号|交易日期|收付标志|交易金额|手续费|柜员号|摘要|备注|对方户名", [
        f"{OWN}|2024-01-03|出|718.71||10081|消费|季度|"], f"{OWN}|2024-01-04|出|0.50|10083|||合成乙公司"),
    "balance of a split table": ("本方账号|交易日期|支出|收入|账户余额|手续费|对方账号|对方户名|摘要|备注", [
        f"{OWN}|2024-01-03|0|89656|589656||||转存|", f"{OWN}|2024-01-04|21424|0||0|{PARTY}|合成乙|消费|"],
        f"{OWN}|2024-01-05|0|498681|0|{PARTY}||消费|季度"),
    "own account without a balance": ("交易日期|收付标志|交易金额|本方账号|对方账号|对方户名|摘要|备注", [
        f"2024-01-03|进|1200.00|{OWN}|{PARTY}|合成甲|转存|", f"2024-01-04|出|300.50|{OWN}|||消费|"], f"2024-01-05|出|45.00|{PARTY}||费用|季度"),
}


@pytest.mark.parametrize("case", MOVED)
def test_cells_moved_by_a_missing_one_are_never_booked(client, make_case, case):
    head, rows, last = MOVED[case]
    summary, *_ = read(client, make_case, "\n".join([head, *rows, last, ""]).replace("|", "\t").encode())
    assert summary["accepted"] == len(rows) and held(summary) == {(len(rows) + 2, "row_width")}


def test_a_first_fee_beside_a_whole_row_is_counted(client, make_case):
    head = ["交易日期", "本方账号", "收付标志", "摘要", "交易金额", "手续费", "备注"]
    rows = [["2024-01-03", OWN, "出", "转存", "80.71", "", ""], ["2024-01-04", OWN, "出", "消费", "237.35", "0.50"]]
    assert read(client, make_case, tsv(head, *rows))[0]["accepted"] == 2


def test_a_fee_is_not_booked_as_the_amount_that_is_missing(client, make_case):
    head = ["本方账号", "交易日期", "收付标志", "交易金额", "手续费", "摘要", "备注"]
    rows = [[OWN, "2024-01-03", "进", "1200.00", "0.50", "转存", ""], [OWN, "2024-01-04", "出", "300.50", "0.50", "消费", ""]]
    summary, *_ = read(client, make_case, tsv(head, *rows, [OWN, "2024-01-05", "出", "0.50", "费用"]))
    assert summary["accepted"] == 2 and held(summary) == {(4, "row_width")}
    assert read(client, make_case, tsv(head, *rows, [OWN, "2024-01-05", "出", "45.00", "0.50", "费用"]))[0]["accepted"] == 3


def test_a_blank_side_missing_beside_a_note_no_row_wrote_books_no_wrong_side(client, make_case):
    head = ["本方账号", "交易日期", "借方发生额", "贷方发生额", "对方账号", "对方户名", "摘要", "备注"]
    rows = [[OWN, "2024-01-03", "", "1200.00", "20010000000000000026", "合成甲", "转存", ""],
            [OWN, "2024-01-04", "300.50", "", "", "", "消费", ""], [OWN, "2024-01-05", "", "88.20", "", "", "汇入", ""]]
    shifted = tsv(head, *rows, [OWN, "2024-01-06", "45.00", "", "", "利息", "季度"])
    summary, *_ = read(client, make_case, shifted)
    assert summary["accepted"] == 3 and held(summary) == {(5, "row_width")}
    for side in (["45.00", "", "", "", "利息"], ["", "45.00", "", "", "利息"], ["", "45.00", "", "合成乙", "利息"]):
        assert read(client, make_case, tsv(head, *rows, [OWN, "2024-01-06", *side]))[0]["accepted"] == 4


@pytest.mark.parametrize("closing", [["合计", "", "300.50", "1300.50"], ["合计：4笔"], ["打印时间：2024-02-01"], ["*** 以上为全部交易 ***"],
                                     ["合计", "", "300.50", "1300.50", "", "", "", "", ""]])
def test_totals_and_printed_notes_after_a_short_last_record_change_nothing(client, make_case, closing):
    head = ["本方账号", "交易日期", "借方发生额", "贷方发生额", "账户余额", "对方账号", "对方户名", "摘要", "备注"]
    rows = [[OWN, "2024-01-03", "0.00", "1200.00", "1200.00", "20010000000000000026", "合成甲", "转存", ""],
            [OWN, "2024-01-04", "300.50", "0.00", "899.50", "", "", "消费", ""]]
    last = [OWN, "2024-01-05", "0.00", "100.50", "1000.00", "", "", "汇入"]
    assert read(client, make_case, tsv(head, *rows, last, closing))[0]["accepted"] == 3
    del last[3]
    summary, *_ = read(client, make_case, tsv(head, *rows, last, closing))
    assert summary["accepted"] == 2 and (4, "row_width") in held(summary)


def test_two_short_records_at_the_end_leave_the_others_counted(client, make_case):
    # The blank end a record lacks is no reason to hold it, whatever follows it (ruling of 2027-01-02).
    for third, last, kept in ((7, 7, 4), (7, 3, 3)):
        summary, *_ = read(client, make_case, tsv(A_HEAD, *A_ROWS[:2], A_ROWS[2][:third], A_ROWS[3][:last]))
        assert summary["accepted"] == kept


SHORT_HEAD = ["本方账号", "交易日期", "借方发生额", "贷方发生额", "账户余额", "对方账号", "对方户名", "摘要", "备注"]
SHORT_ROWS = [[OWN, "2024-01-03", "0.00", "1200.00", "1200.00", "20010000000000000026", "合成甲", "转存", ""],
              [OWN, "2024-01-04", "300.50", "0.00", "899.50", "", "", "消费", ""],
              [OWN, "2024-01-05", "0.00", "100.50", "1000.00", "", "", "汇入", ""],
              [OWN, "2024-01-06", "50.00", "0.00", "950.00", "20010000000000000026", "合成甲", "转存", ""]]


@pytest.mark.parametrize("short", [{0}, {1}, {2}, {3}, {1, 2}, {0, 1}, {2, 3}, {0, 1, 2}, {1, 2, 3}])
@pytest.mark.parametrize("closing,held_lines", [([], 0), ([["*** 以上为全部交易 ***"]], 0), ([["合计", "", "350.50", "1300.50"]], 0), ([["漏打一笔，见凭证"]], 1)])
def test_a_payment_short_of_blank_cells_counts_wherever_it_stands(client, make_case, short, closing, held_lines):
    rows = [row[:8] if number in short else row for number, row in enumerate(SHORT_ROWS)]
    summary, case, view = read(client, make_case, tsv(SHORT_HEAD, *rows, *closing))
    assert (summary["accepted"], summary["unresolved"]) == (4, held_lines), summary["reason_counts"]
    assert set(booked(client, case, view)) == {("in", "1200.00"), ("out", "300.50"), ("in", "100.50"), ("out", "50.00")}


@pytest.mark.parametrize("at", [0, 1, 2])
@pytest.mark.parametrize("gone", [2, 3, 4])
def test_a_payment_that_lost_a_cell_further_left_is_held_wherever_it_stands(client, make_case, at, gone):
    rows = [list(row) for row in SHORT_ROWS]
    del rows[at][gone]
    summary, *_ = read(client, make_case, tsv(SHORT_HEAD, *rows, ["*** 以上为全部交易 ***"]))
    assert summary["accepted"] == 3 and held(summary) == {(at + 2, "row_width")}


@pytest.mark.parametrize("at", [1, 3])
def test_a_remark_moved_under_the_currency_is_no_currency(client, make_case, at):
    head = ["本方账号", "交易日期", "借方发生额", "贷方发生额", "账户余额", "柜员号", "币种", "备注"]
    rows = [[*row[:5], "", "CNY", "货款"] for row in SHORT_ROWS]
    del rows[at][5]
    rows[at][5] = ""
    summary, *_ = read(client, make_case, tsv(head, *rows))
    assert summary["accepted"] == 3 and held(summary) == {(at + 2, "row_width")}
    rows[at][5:] = ["房租", ""]
    summary, *_ = read(client, make_case, tsv(head, *rows[:at], [*rows[at][:5], "", "房租"], *rows[at + 1:]))
    assert summary["accepted"] == 3 and held(summary) == {(at + 2, "row_width")}


@pytest.mark.parametrize("short,ending,foreign", [(at, ending, foreign) for at in (1, 4) for ending, foreign in (
    (["USD"], None), (["附言"], 0), (["附言"], 3), ([], 2), (["附言"], None), (["", ""], 0))])
def test_a_payment_that_lost_its_currency_is_in_yuan_only_where_no_record_names_another(client, make_case, short, ending, foreign):
    head = ["本方账号", "交易日期", "对方户名", "收付标志", "交易金额", "账户余额", "备注", "币种"]
    rows = [[OWN, f"2024-01-0{day}", "合成甲", "出", f"{day}.50", f"{1000 - sum(n + .5 for n in range(1, day + 1)):.2f}",
             "附言" if day == 3 else "", "USD" if foreign == day - 1 else "CNY"] for day in range(1, 6)]
    rows[short] = [*rows[short][:6], *ending]
    summary, *_ = read(client, make_case, tsv(head, *rows))
    waits = foreign is not None or ending == ["USD"]
    if len(rows[short]) < len(head):
        assert held(summary) == ({(short + 2, "row_width")} if waits else set()), (short, ending, foreign)
    assert summary["currency_totals"].get("USD") == (f"{foreign + 1}.50" if foreign is not None else None)


@pytest.mark.parametrize("last", [
    [OWN, "2024-01-06", "45.00"],                                      # the other amount column is gone
    [OWN, "2024-01-06"],
    [OWN],
    [OWN, "2024-01-06", "1200.00", "20010000000000000026", "合成甲", "转存"],   # one cell short in the middle
    [OWN, "2024-01-06", "45.00", "", "", "", ""],                       # an amount blank where every record writes one
    ["2024-01-06", "45.00", "0.00", "", "", "费用"],
    ["合计", "4", "345.50", "1288.20"]])
def test_a_last_record_that_lost_more_is_held_alone(client, make_case, last):
    summary, case, view = read(client, make_case, tsv(A_HEAD, *A_ROWS[:-1], last))
    assert summary["accepted"] == 3
    assert summary["currency_totals"] == {"CNY": "1588.70"}
    assert set(booked(client, case, view)) == A_MONEY - {("out", "45.00")}


@pytest.mark.parametrize("money,last,kept", [
    (("0.00", "1200.00"), ("0.00", "45.00"), 4), (("0.00", "1200.00"), ("0.00", "45.0"), 3), (("0.00", "1200.00"), ("0.00", "45"), 3),
    (("0", "1200"), ("0", "450"), 3), (("0", "1200"), ("0", "4500"), 3)])
def test_a_file_cut_inside_a_cell_books_no_part_of_it(client, make_case, money, last, kept):
    head = [*A_HEAD[:4], "对方账户", "对方户名"]
    zero, some = money
    rows = [[OWN, "2024-01-03", zero, some, "", ""], [OWN, "2024-01-04", some, zero, "", ""], [OWN, "2024-01-05", zero, some, "", ""]]
    assert read(client, make_case, tsv(head, *rows, [OWN, "2024-01-06", *last], end=""))[0]["accepted"] == kept


@pytest.mark.parametrize("last", ["45.00", "45.0", "4500.00"])
def test_a_file_that_ends_its_last_line_is_not_cut_inside_a_cell(client, make_case, last):
    head, rows = [*A_HEAD[:4], "对方账户", "对方户名"], [[*row[:4], "", ""] for row in A_ROWS[:3]]
    assert read(client, make_case, tsv(head, *rows, [OWN, "2024-01-06", "0.00", last]))[0]["accepted"] == 4


def test_a_file_cut_inside_a_counterparty_account_counts_the_row_and_gives_it_to_nobody(client, make_case):
    head = [*A_HEAD[:4], "对方账户", "对方户名"]
    rows = [[*A_ROWS[0][:4], "6222000000000026", ""], [*A_ROWS[1][:4], "6222000000000000026", ""], [*A_ROWS[2][:4], "", ""]]
    for number, end, party in (("6222000000000042", "", ""), ("6222000000000042", "\n", "6222000000000042"),
                               ("6222000000000026", "", "6222000000000026")):   # written whole above
        summary, case, view = read(client, make_case, tsv(head, *rows, [*A_ROWS[3][:4], number], end=end))
        assert summary["accepted"] == 4
        assert booked(client, case, view)["out", "45.00"]["payee_account"] == party


BALANCED = ["本方账号", "交易日期", "收付标志", "交易金额", "账户余额", "摘要", "备注"]
BALANCED_ROWS = [[OWN, "2024-01-03", "进", "1200", "1200", "转存", "甲"], [OWN, "2024-01-04", "出", "300", "900", "消费", "乙"]]


@pytest.mark.parametrize("last,kept", [
    ([OWN, "2024-01-05", "出", "45.50", "854.50"], True),     # whole yuan above, cents here; notes above, none here
    ([OWN, "2024-01-05", "出", "45.50", "854.5"], True),
    ([OWN, "2024-01-05", "出", "45.50", "85"], False),         # does not go on from the row above
    ([OWN, "2024-01-05", "出", "45.50", "855.50"], False),
    ([OWN, "2024-01-05", "出", "854.50"], False)])
@pytest.mark.parametrize("end", ["\n", ""])
def test_a_balance_that_goes_on_books_the_last_record_however_it_is_written(client, make_case, last, kept, end):
    summary, case, view = read(client, make_case, tsv(BALANCED, *BALANCED_ROWS, last, end=end))
    assert summary["accepted"] == 2 + kept
    if kept:
        assert ("out", "45.50") in booked(client, case, view)
        return
    [row] = [row for row in summary["unresolved_examples"] if row["source_row"] == 4]
    assert row["reason_code"] == "row_width"
    plan = table_import.parse(tsv(BALANCED, *BALANCED_ROWS, last, end=end), suffix=".tsv", _structure_reading=True, _amount_sign=True,
                              _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True)
    question = json.loads(plan["records"][-1]["details"][table_structure_reading.TAIL_QUESTION_FIELD])
    assert question == {"cells": len(last), "columns": len(BALANCED)}


@pytest.mark.parametrize("written,kept", [("人民币", True), ("美元", False)])
def test_a_currency_lost_with_the_end_is_never_taken_for_cny(client, make_case, written, kept):
    head = [*BALANCED[:5], "币种", "摘要"]
    rows = [[*row[:5], written, "转存"] for row in BALANCED_ROWS]
    summary, *_ = read(client, make_case, tsv(head, *rows, [OWN, "2024-01-05", "出", "45", "855"]))
    assert summary["accepted"] == 2 + kept


WHOLE = ["交易日期", "本方账号", "借贷标志", "交易金额", "余额"]
OLDEST_FIRST = [["2024-01-03", OWN, "贷", "1000.00", "1000.00"], ["2024-01-04", OWN, "借", "50.00", "950.00"]]
NEWEST_FIRST = [["2024-01-05", OWN, "借", "50.00", "850.00"], ["2024-01-04", OWN, "贷", "100.00", "900.00"]]
OLDEST_LAST, NEWEST_LAST = ["2024-01-05", OWN, "借", "50.00", "900.00"], ["2024-01-03", OWN, "贷", "60.00", "800.00"]


def _with(rows, *more):
    return [[*row, *cells] for row, cells in zip(rows, more)]


HELD = {
    "newest first, an amount lost and the available balance in the balance's place": (
        [*WHOLE, "可用余额", "手续费", "备注"], _with(NEWEST_FIRST, ["850.00", "", ""], ["900.00", "", ""]),
        [*NEWEST_LAST[:3], "800.00", "800.00", "0.50"]),
    "newest first, a teller in the amount's place": (
        [*WHOLE[:4], "柜员号", "余额", "可用余额", "手续费", "备注"],
        [[*row[:4], teller, row[4], row[4], "", ""] for row, teller in zip(NEWEST_FIRST, ("10011", "10012"))],
        [*NEWEST_LAST[:3], "10013", "800.00", "800.00", "0.50"]),
    "the summary in the status's place": (
        [*WHOLE, "交易状态", "摘要"], _with(OLDEST_FIRST, ["成功", "转存"], ["成功", "消费"]), [*OLDEST_LAST, "转存"]),
    "a booked amount cut": (
        [*WHOLE, "记账金额", "备注"], _with(OLDEST_FIRST, ["1000.00", ""], ["50.00", ""]), [*OLDEST_LAST, "5"]),
    "a fee in the booked amount's place": (
        [*WHOLE, "入账金额", "手续费", "备注"], _with(OLDEST_FIRST, ["1000.00", "0.50", ""], ["50.00", "0.50", ""]), [*OLDEST_LAST, "0.50"]),
    "a currency under another name lost": (
        [*WHOLE, "摘要", "货币代码"], _with(OLDEST_FIRST, ["转存", "USD"], ["消费", "USD"]), [*OLDEST_LAST, "转存"]),
    "the currency of a later region lost": (
        [*WHOLE, "摘要", "备注"], [*_with(OLDEST_FIRST, ["转存", ""], ["消费", "甲"]), [*WHOLE, "摘要", "币种"],
                                   ["2024-01-05", OWN, "贷", "5000.00", "5000.00", "转存", "美元"]],
        ["2024-01-06", OWN, "借", "100.00", "4900.00", "转存"]),
    "newest first, an amount lost beside a frozen part": (
        [*WHOLE, "可用余额", "手续费", "备注"], _with(NEWEST_FIRST, ["750.00", "", ""], ["800.00", "", ""]),
        [*NEWEST_LAST[:3], "800.00", "800.00", "0.50"]),
    "newest first, a blank in the result's place": (
        [*WHOLE, "交易结果", "摘要", "备注"], _with(NEWEST_FIRST, ["成功", "转存", ""], ["成功", "消费", ""]), [*NEWEST_LAST, "", "季度"]),
    "an unmoved balance in the lost amount's place": (
        [*WHOLE, "冻结金额", "可用余额", "柜员号", "摘要"], _with(OLDEST_FIRST, ["0.00", "1000.00", "10011", "转存"], ["0.00", "950.00", "10012", "消费"]),
        ["2024-01-05", OWN, "借", "950.00", "0.00", "950.00", "10013", "转存"]),
    "the balance and a copy of the amount in the places of the amount and the balance": (
        [*WHOLE, "原币金额", "摘要", "备注", "渠道"], _with(OLDEST_FIRST, ["1000.00", "转存", "甲", "网银"], ["50.00", "消费", "", "网银"]),
        ["2024-01-05", OWN, "借", "850.00", "100.00", "", "乙"]),
    "a copy of the amount after a row of nothing": (
        [*WHOLE, "原币金额", "摘要", "备注", "渠道"],
        [["2024-01-03", OWN, "贷", "1000.00", "1000.00", "1000.00", "转存", "甲", "网银"], ["2024-01-04", OWN, "借", "0.00", "1000.00", "0.00", "", "", "网银"]],
        ["2024-01-05", OWN, "借", "900.00", "100.00", "", "乙"]),
    "a copy of the amount left blank once": (
        [*WHOLE, "原币金额", "摘要"], _with(OLDEST_FIRST, ["", "转存"], ["50.00", "消费"]), ["2024-01-05", OWN, "借", "850.00", "100.00"]),
    "a copy of the amount blank in the row above": (
        [*WHOLE, "原币金额", "摘要"], _with(OLDEST_FIRST, ["1000.00", "转存"], ["", "消费"]), ["2024-01-05", OWN, "借", "850.00", "100.00"]),
    "a copy of the amount after a first amount equal to its balance": (
        [*WHOLE, "原币金额", "实付", "摘要", "备注"], _with(OLDEST_FIRST, ["1000.00", "", "转存", "甲"], ["50.00", "", "消费", "甲"]),
        ["2024-01-05", OWN, "借", "850.00", "100.00", "100.00", "", "消费"]),
    "copies of the amount and the balance by turns": (
        [*WHOLE, "原币金额", "可用余额", "折算金额", "摘要", "备注"],
        _with(OLDEST_FIRST, ["1000.00", "1000.00", "1000.00", "转存", "甲"], ["50.00", "950.00", "50.00", "", ""]),
        ["2024-01-05", OWN, "借", "850.00", "100.00", "850.00", "100.00"]),
    "the counterparty, another own account, in the own one's place": (
        ["交易日期", "借贷标志", "交易金额", "余额", "本方账号", "对方账号", "备注"],
        [["2024-01-03", "贷", "300.00", "300.00", PARTY, OWN, ""], ["2024-01-04", "贷", "1000.00", "1000.00", OWN, PARTY, ""],
         ["2024-01-05", "借", "100.00", "900.00", OWN, PARTY, ""]], ["2024-01-06", "借", "100.00", "800.00", PARTY])}


def _last_record(head, rows, last, end="\n"):
    plan = table_import.parse(tsv(head, *rows, last, end=end), suffix=".tsv", _structure_reading=True, _amount_sign=True,
                              _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True)
    record = plan["records"][-1]
    return record, plan["rows"][-1] if record["disposition"] == "accepted" else None


@pytest.mark.parametrize("case", HELD)
def test_a_balance_that_goes_on_never_books_what_moved_or_was_lost(case):
    head, rows, last = HELD[case]
    for end in ("\n", ""):
        record, _ = _last_record(head, rows, last, end)
        assert (record["disposition"], record["reason_code"]) == ("unresolved", "row_width"), end


@pytest.mark.parametrize("right,last", [("可用余额", "900.00"), ("原币金额", "100.00")])
def test_the_first_balance_equals_its_amount_and_a_copy_is_of_either(right, last):
    record, _ = _last_record([*WHOLE, right, "摘要", "备注"], _with(OLDEST_FIRST[:1], ["1000.00", "", ""]),
                             ["2024-01-05", OWN, "借", "100.00", "900.00", last])
    assert record["disposition"] == "accepted"


def test_a_copy_of_either_split_amount_is_a_copy():
    rows = [["2024-01-03", OWN, "", "1010.00", "1010.00", "1010.00", ""], ["2024-01-04", OWN, "10.00", "", "1000.00", "10.00", ""],
            ["2024-01-05", OWN, "", "50.00", "1050.00", "50.00", ""]]
    record, booked_row = _last_record(["交易日期", "本方账号", "支出", "收入", "余额", "原币金额", "备注"], rows,
                                      ["2024-01-06", OWN, "200.00", "", "850.00", "200.00"])
    assert record["disposition"] == "accepted" and booked_row["payer_account"] == OWN and str(booked_row["amount"]) == "200.00"


COUNTED = {   # the last record, and what is asked about it
    "newest first, the status lost": (
        [*WHOLE, "交易状态", "摘要"], _with(NEWEST_FIRST, ["成功", "转存"], ["成功", "消费"]), NEWEST_LAST, ["status"]),
    "newest first, a result lost": (
        [*WHOLE, "摘要", "交易结果"], _with(NEWEST_FIRST, ["转存", "成功"], ["消费", "成功"]), [*NEWEST_LAST, "转存"], ["status"]),
    "newest first, the status lost where every amount is the same": (
        [*WHOLE, "摘要", "交易状态"], [["2024-01-05", OWN, "借", "100.00", "700.00", "消费", "成功"], ["2024-01-04", OWN, "借", "100.00", "800.00", "消费", "成功"]],
        ["2024-01-03", OWN, "借", "100.00", "900.00", "消费"], ["status"]),
    "the status of a later region lost, newest first": (
        [*WHOLE, "摘要", "备注"], [*_with(OLDEST_FIRST, ["转存", ""], ["消费", "甲"]), [*WHOLE, "摘要", "交易状态"],
                                   *_with(NEWEST_FIRST, ["转存", "成功"], ["消费", "成功"])], [*NEWEST_LAST, "转存"], ["status"]),
    "a balance that does not go on and a status lost": (
        [*WHOLE, "摘要", "交易状态"], _with(OLDEST_FIRST, ["转存", "成功"], ["消费", "成功"]), [*OLDEST_LAST[:4], "77.00", "转存"], ["balance", "status"]),
    "a reversal flag lost, newest first": (
        [*WHOLE, "摘要", "冲正标志"], _with(NEWEST_FIRST, ["转存", "0"], ["消费", "0"]), [*NEWEST_LAST, "转存"], ["status"]),
    "a balance under 本次余额": (
        [*WHOLE[:4], "本次余额", "交易详情"], _with(OLDEST_FIRST, ["转存"], ["消费"]), OLDEST_LAST, None),
    "a balance under 本次余额 that does not go on": (
        [*WHOLE[:4], "本次余额", "交易详情"], _with(OLDEST_FIRST, ["转存"], ["消费"]), [*OLDEST_LAST[:4], "77.00"], ["balance"]),
    "a flag last beside a note no row wrote": (
        ["交易日期", "本方账号", "交易金额", "借贷标志", "备注"],
        [["2024-01-03", OWN, "100.00", "贷", ""], ["2024-01-04", OWN, "50.00", "借", ""]], ["2024-01-05", OWN, "45.00", "借"], None),
    "a currency last beside a note written above": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "币种", "备注"],
        [["2024-01-03", OWN, "贷", "100.00", "人民币", "甲"], ["2024-01-04", OWN, "借", "50.00", "人民币", ""]],
        ["2024-01-05", OWN, "借", "45.00", "人民币"], None),
    "a status last, the note lost": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "交易状态", "备注"],
        [["2024-01-03", OWN, "贷", "100.00", "成功", ""], ["2024-01-04", OWN, "借", "50.00", "成功", ""]],
        ["2024-01-05", OWN, "借", "45.00", "成功"], None),
    "a flag of nought beside a balance of nought": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "余额", "批量交易明细标志", "摘要"],
        [["2024-01-03", OWN, "贷", "50.00", "50.00", "0", "转存"], ["2024-01-04", OWN, "借", "50.00", "0.00", "0", "消费"],
         ["2024-01-05", OWN, "贷", "80.00", "80.00", "0", "转存"]], ["2024-01-06", OWN, "借", "20.00", "60.00", "0"], None)}


@pytest.mark.parametrize("case", COUNTED)
def test_a_last_record_whose_cells_all_stand_in_place_is_counted_and_its_doubts_asked(case):
    head, rows, last, doubts = COUNTED[case]
    record, booked_row = _last_record(head, rows, last)
    amount = head.index("交易金额")
    assert record["disposition"] == "accepted" and str(booked_row["amount"]) == last[amount]
    assert (booked_row["payer_account"] == OWN) == (last[head.index("借贷标志")] == "借")
    question = record["details"].get(table_structure_reading.TAIL_QUESTION_FIELD)
    assert (question and json.loads(question)) == (doubts and {"cells": len(last), "columns": len(head), "doubts": doubts})


def test_a_new_name_beside_a_blank_side_and_a_first_record_are_counted():
    head = ["交易日期", "本方账号", "收入", "支出", "对方户名", "备注"]
    rows = [["2024-01-03", OWN, "100.00", "", "合成甲", ""], ["2024-01-04", OWN, "", "50.00", "合成乙", ""]]
    record, booked_row = _last_record(head, rows, ["2024-01-05", OWN, "45.00", "", "合成丙"])
    assert record["disposition"] == "accepted" and booked_row["payee_account"] == OWN
    # The oldest row, last, may well be the account's first amount.
    rows = [["2024-01-06", OWN, "贷", "20.00", "120.00", "转存"], ["2024-01-05", OWN, "贷", "50.00", "100.00", "转存"]]
    record, booked_row = _last_record([*WHOLE, "摘要"], rows, ["2024-01-04", OWN, "贷", "50.00", "50.00"])
    assert record["disposition"] == "accepted" and str(booked_row["amount"]) == "50.00"


MAY_HAVE_MOVED = {   # a cell is missing further left, or one that tells the amount, direction or currency is lost
    "the amount is missing and the fee stands there": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "手续费"], [["2024-01-03", OWN, "借", "508.00", "0"], ["2024-01-04", OWN, "借", "764.00", ""]],
        ["2024-01-05", OWN, "借", "0.50"]),
    "the balance is missing and the frozen amount stands there": (
        [*WHOLE, "冻结金额"], [["2024-01-03", CARD, "借", "673.68", "2153.73", "0.00"], ["2024-01-04", CARD, "借", "2153.73", "0.00", ""],
                             ["2024-01-05", CARD, "贷", "172.97", "172.97", "0.00"]], ["2024-01-06", OWN, "借", "809.83", "0.00"]),
    "a blank side is missing, newest first": (
        ["交易日期", "本方账号", "收入", "支出", "账户余额", "记账币种", "冻结金额"],
        [["2024-01-05", OWN, "", "619.77", "-357.57", "CNY", "0.00"], ["2024-01-04", OWN, "262.20", "", "262.20", "CNY", "0.00"]],
        ["2024-01-03", OWN, "7501.28", "0.00", "0.00"]),
    "the counterparty's account stands in the amount": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "对方账号"], [["2024-01-04", OWN, "贷", "681.75", PARTY], ["2024-01-03", OWN, "贷", "788", PARTY]],
        ["2024-01-02", OWN, "借", "200100026"]),
    "a teller number under a heading that wrote letters": (
        ["交易日期", "本方账号", "支出", "收入", "柜员号", "摘要"],
        [["2024-01-03", OWN, "8100", "0", "A021", "转存"], ["2024-01-04", OWN, "0", "5200", "A021", "消费"]],
        ["2024-01-05", OWN, "0", "10011"]),
    "a branch number under a heading that wrote a name": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "交易机构", "摘要"],
        [["2024-01-03", OWN, "借", "8100", "总行", "转存"], ["2024-01-04", OWN, "贷", "5200", "总行", "消费"]],
        ["2024-01-05", OWN, "借", "1001"]),
    "an available balance no row wrote": (
        [*WHOLE, "可用余额", "摘要"], [["2024-01-03", OWN, "借", "1824.01", "15560.99", "", "消费"],
                                    ["2024-01-04", OWN, "贷", "2679.84", "18240.83", "", "消费"]],
        ["2024-01-05", OWN, "贷", "21931.13", "21931.13"]),
    "an interest no row wrote": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "利息", "摘要"],
        [["2024-01-03", OWN, "借", "10.01", "", "消费"], ["2024-01-04", OWN, "贷", "20.02", "", "转存"]], ["2024-01-05", OWN, "贷", "1.25"]),
    "a blank side before a name and a summary": (
        ["交易日期", "本方账号", "收入", "支出", "对方户名", "摘要"],
        [["2024-01-03", OWN, "100.00", "", "合成甲", ""], ["2024-01-04", OWN, "", "50.00", "合成乙", "消费"]],
        ["2024-01-05", OWN, "45.00", "", "消费"]),
    "a blank side before a name, a summary and a note no row wrote": (
        ["交易日期", "本方账号", "收入", "支出", "对方户名", "摘要", "备注"],
        [["2024-01-03", OWN, "100.00", "", "合成甲", "转存", ""], ["2024-01-04", OWN, "", "50.00", "合成乙", "消费", ""],
         ["2024-01-05", OWN, "200.00", "", "合成乙", "转存", ""]], ["2024-01-06", OWN, "45.00", "", "消费", "退款"]),
    "a blank side before words under 冻结原因": (
        ["交易日期", "本方账号", "收入", "支出", "摘要", "冻结原因"],
        [["2024-01-03", OWN, "100.00", "", "", ""], ["2024-01-04", OWN, "", "50.00", "消费", ""], ["2024-01-05", OWN, "200.00", "", "", ""]],
        ["2024-01-06", OWN, "45.00", "", "司法"]),
    "a blank side and another blank before a summary": (
        ["交易日期", "本方账号", "收入", "支出", "对方户名", "对方账号", "摘要"],
        [["2024-01-03", OWN, "100.00", "", "合成甲", PARTY, "转存"], ["2024-01-04", OWN, "", "50.00", "合成乙", PARTY, "消费"],
         ["2024-01-05", OWN, "200.00", "", "合成乙", "", ""]], ["2024-01-06", OWN, "45.00", "", "消费"]),
    **{f"a blank side before {heading} no row wrote": (
        ["交易日期", "本方账号", "收入", "支出", heading, "对方户名", "凭证号"],
        [["2024-01-03", OWN, "100.00", "", "", "合成甲", "1001"], ["2024-01-04", OWN, "", "50.00", "", "合成乙", "1002"],
         ["2024-01-05", OWN, "200.00", "", "", "合成乙", "1003"]], ["2024-01-06", OWN, "45.00", "", "合成甲", "PZ1004"])
       for heading in ("可用余额", "利息", "汇率", "备注", "交易类型")},
    "an available balance no row wrote, newest first": (
        [*WHOLE, "可用余额", "摘要"],
        [["2024-01-06", OWN, "贷", "20.00", "470.00", "", "转存"], ["2024-01-05", OWN, "贷", "100.00", "450.00", "", "转存"],
         ["2024-01-04", OWN, "贷", "200.00", "350.00", "", "消费"]], ["2024-01-03", OWN, "贷", "150.00", "150.00"]),
    "a frozen amount after one row": (
        [*WHOLE, "冻结金额", "摘要"], [["2024-01-03", OWN, "贷", "3572.20", "3572.20", "0.00", "转存"]],
        ["2024-01-04", OWN, "贷", "6441.11", "0.00"]),
    **{f"an operator number under {heading}": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", heading, "摘要"],
        [["2024-01-03", OWN, "借", "8100", "A021", "转存"], ["2024-01-04", OWN, "贷", "5200", "A021", "消费"]],
        ["2024-01-05", OWN, "借", "10011"]) for heading in ("操作员", "分行", "流水", "业务种类")},
    "本次余额 lost": (
        [*WHOLE[:4], "摘要", "本次余额"], [[*row[:4], "转存", row[4]] for row in OLDEST_FIRST], [*OLDEST_LAST[:4], "转存"]),
    "a fee under a balance that goes on by both": (
        ["交易日期", "本方账号", "借贷标志", "交易金额", "余额", "对方户名", "手续费", "摘要"],
        [["2024-01-03", OWN, "贷", "200.00", "200.00", "合成甲", "0.00", "转存"], ["2024-01-04", OWN, "贷", "10.00", "210.00", "合成甲", "0.00", "转存"]],
        ["2024-01-05", OWN, "贷", "200.00", "410.00", "10.00"]),
    "the currency lost": (
        [*WHOLE, "摘要", "币种"], _with(NEWEST_FIRST, ["转存", "人民币"], ["消费", "人民币"]), [*NEWEST_LAST, "转存"]),
    "the balance lost": ([*WHOLE[:4], "摘要", "余额"], [[*row[:4], "转存", row[4]] for row in OLDEST_FIRST], [*OLDEST_LAST[:4], "转存"])}


@pytest.mark.parametrize("case", MAY_HAVE_MOVED)
def test_a_last_record_that_may_have_lost_a_cell_further_left_is_held(case):
    record, _row = _last_record(*MAY_HAVE_MOVED[case])
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "row_width")


@pytest.mark.parametrize("rows,last", [
    (OLDEST_FIRST, ["2024-01-05", OWN, "借", "950.00", "0.00", "10013"]),                                      # emptied
    ([OLDEST_FIRST[0], ["2024-01-04", OWN, "借", "1000.00", "0.00"]], ["2024-01-05", OWN, "贷", "60.00", "60.00", "10013"])])   # and filled
def test_an_account_emptied_or_filled_beside_a_teller_is_counted(rows, last):
    available = [row[4] for row in rows]
    for right, above, own in (("柜员号", ("10011", "10012"), "10013"), ("可用余额", available, last[4])):
        record, booked_row = _last_record([*WHOLE, right, "摘要"], _with(rows, [above[0], "转存"], [above[1], "消费"]), [*last[:5], own])
        assert record["disposition"] == "accepted" and str(booked_row["amount"]) == last[3], right


@pytest.mark.parametrize("right,above,number", [
    ("交易流水号", ("8000000000000001", "8000000000000002"), "8000000000000003"),
    ("对方行号", ("102100099996", "102100099996"), "102100099996"), ("联系电话", ("13800000000", "13800000001"), "13800000002"),
    ("手机号", ("", ""), "13800000002"), ("商户号", ("M001", "M002"), "105290012345678"), ("对方证件号", ("SYN-X", ""), "990000000000000036")])
def test_a_number_written_further_right_is_no_counterparty_account(right, above, number):
    rows = _with(OLDEST_FIRST, [PARTY, above[0]], [PARTY, above[1]])
    record, booked_row = _last_record([*WHOLE, "对方账号", right], rows, [*OLDEST_LAST, number])
    assert (str(booked_row["amount"]), booked_row["payer_account"], booked_row["payee_account"]) == ("50.00", OWN, "")
    assert "可能是右边移来的" in json.dumps(record["details"], ensure_ascii=False)
    # An account written above in that column is that account.
    assert _last_record([*WHOLE, "对方账号", right], rows, [*OLDEST_LAST, PARTY])[1]["payee_account"] == PARTY


@pytest.mark.parametrize("head,rows,last,cut", [
    (["交易日期", "本方账号", "支出", "账户余额", "收入"], [["2024-01-03", OWN, "", "1000.00", "1000.00"], ["2024-01-04", OWN, "50.00", "950.00", ""]],
     ["2024-01-05", OWN, "50.00", "900.00"], 1),
    (["交易日期", "本方账号", "借贷标志", "账户余额", "交易金额", "摘要"], [["2024-01-03", OWN, "贷", "1000.00", "1000.00", ""], ["2024-01-04", OWN, "借", "950.00", "50.00", ""]],
     ["2024-01-05", OWN, "借", "900.00"], 2)])
def test_an_amount_right_of_the_balance_may_be_lost(client, make_case, head, rows, last, cut):
    summary, *_ = read(client, make_case, tsv(head, *rows, last))
    assert summary["accepted"] == 2 and held(summary) == {(4, "row_width")}
    assert read(client, make_case, tsv(head, *rows, [*last, *["50.00", ""][-cut:]]))[0]["accepted"] == 3


def test_an_account_that_begins_a_longer_one_is_not_known_whole():
    rows = _with(OLDEST_FIRST, [PARTY, ""], [PARTY[:16], ""])
    assert _last_record([*WHOLE, "对方账号", "备注"], rows, [*OLDEST_LAST, PARTY[:16]], "")[1]["payee_account"] == ""
    assert _last_record([*WHOLE, "对方账号", "备注"], rows, [*OLDEST_LAST, PARTY[:16]])[1]["payee_account"] == PARTY[:16]


@pytest.mark.parametrize("head,rows,last,kept", [
    (["本方账号", "收付标志", "交易金额", "交易时间", "摘要"], [[OWN, "进", "1200.00", "2024-01-03 10:11:12", ""], [OWN, "出", "300.50", "2024-01-04 10:11:12", ""]],
     [OWN, "出", "45.00", "2024-01-05 10:11:12"], True),
    (["本方账号", "收付标志", "交易金额", "交易时间", "摘要"], [[OWN, "进", "1200.00", "2024-01-03 10:11:12", ""], [OWN, "出", "300.50", "2024-01-04 10:11:12", ""]],
     [OWN, "出", "45.00", "2024-01-05 10:11"], False),
    (["交易日期", "收付标志", "交易金额", "本方账号", "摘要"], [["2024-01-03", "进", "1200.00", OWN, ""], ["2024-01-04", "出", "300.50", OWN, ""]],
     ["2024-01-05", "出", "45.00", OWN], True),
    (["交易日期", "收付标志", "交易金额", "本方账号", "摘要"], [["2024-01-03", "进", "1200.00", OWN, ""], ["2024-01-04", "出", "300.50", OWN, ""]],
     ["2024-01-05", "出", "45.00", OWN[:-3]], False)])
def test_the_last_cell_of_an_unfinished_line_must_be_known_whole(client, make_case, head, rows, last, kept):
    assert read(client, make_case, tsv(head, *rows, last, end=""))[0]["accepted"] == 2 + kept


def test_a_short_record_before_the_last_is_read_as_the_last_one_is(client, make_case):
    rows = [A_ROWS[0], A_ROWS[1][:7], *A_ROWS[2:]]
    assert read(client, make_case, tsv(A_HEAD, *rows))[0]["accepted"] == 4
    # Another record writes the column it lacks, but every cell it has can only stand where it stands.
    rows = [A_ROWS[0], A_ROWS[1][:7], [*A_ROWS[2][:7], "备考"], A_ROWS[3]]
    assert read(client, make_case, tsv(A_HEAD, *rows))[0]["accepted"] == 4


def test_every_separator_and_several_blank_lines_after(client, make_case):
    assert read(client, make_case, tsv(A_HEAD, *A_ROWS, cut=1, sep=",") + b"\n\n", "小表.csv")[0]["accepted"] == 4


@pytest.mark.parametrize("value", ["合成本人", "未知"])
def test_a_role_heading_is_checked_by_its_cells_beside_split_amounts(client, make_case, value):
    rows = [[value, *row[1:]] for row in A_ROWS]
    # The heading alone says whose the column is (F84): a name in it is kept as written.
    assert read(client, make_case, tsv(A_HEAD, *rows))[0]["accepted"] == (0 if value == "未知" else 4)


# 客户帐号 is 客户账号, which has always named the own account beside another one.
@pytest.mark.parametrize("heading", ["核算账号", "我行账户", "开户账号"])
@pytest.mark.parametrize("number", ["12340001", "99990000000000001111"])
def test_an_own_account_known_before_stays_beside_split_amounts(client, make_case, heading, number):
    head = [heading, *A_HEAD[1:7]]
    rows = [[number, *row[1:7]] for row in A_ROWS]
    for content in (tsv([f"账号：{OWN}"], head, *rows), tsv([f"账号：{OWN}"], head, *rows[:2], head, *rows[2:]),
                    tsv([*head, "本方卡号"], *([*row, OWN] for row in rows)), tsv([*head, "卡号"], *([*row, OWN] for row in rows))):
        _summary, case, view = read(client, make_case, content)
        assert set(booked(client, case, view)) == A_MONEY


def test_a_second_name_of_a_role_never_holds_a_split_row(client, make_case):
    head = ["本方账号", *A_HEAD[1:7], "对方客户名"]
    rows = [[*row[:7], "合成另写"] for row in A_ROWS]
    assert read(client, make_case, tsv(head, *rows))[0]["accepted"] == 4


def test_the_counterparty_is_the_account_that_traded_and_else_the_one_booked(client, make_case):
    rows = [c_row("20240103", "0.00", "1200.00", "1200.00", "622200000000001", "6222000000000026", booked_name="合成记账", traded_name="合成交易"),
            c_row("20240104", "300.50", "0.00", "899.50", "6222000000000034", "", booked_name="合成记账", traded_name=""),
            c_row("20240105", "0.00", "100.50", "1000.00", "", "", booked_name="", traded_name="合成交易"),
            c_row("20240106", "45.00", "0.00", "955.00", "", "6222000000000042", booked_name="合成记账", traded_name="")]
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *rows))
    flows = booked(client, case, view)
    party = {key: (flow["payer_account"], flow["payer_name"]) if key[0] == "in" else (flow["payee_account"], flow["payee_name"])
             for key, flow in flows.items()}
    assert party == {("in", "1200.00"): ("6222000000000026", "合成交易"), ("out", "300.50"): ("6222000000000034", "合成记账"),
                     ("in", "100.50"): ("", "合成交易"), ("out", "45.00"): ("6222000000000042", "")}


def parties(client, case, view):
    return {key: (flow["payer_account"], flow["payer_name"]) if key[0] == "in" else (flow["payee_account"], flow["payee_name"])
            for key, flow in booked(client, case, view).items()}


PAIRED = [c_row("20240103", "0.00", "1200.00", "1200.00", "6222000000000000109", "6217000000000000307", booked_name="记甲", traded_name="交甲"),
          c_row("20240104", "300.50", "0.00", "899.50", "6222000000000000208", "", booked_name="记乙", traded_name=""),
          c_row("20240105", "0.00", "100.50", "1000.00", "", "6217000000000000406", booked_name="", traded_name="交丙"),
          c_row("20240106", "45.00", "0.00", "955.00", "", "", booked_name="", traded_name="")]
PAIRED_PARTIES = {("in", "1200.00"): ("6217000000000000307", "交甲"), ("out", "300.50"): ("6222000000000000208", "记乙"),
                  ("in", "100.50"): ("6217000000000000406", "交丙"), ("out", "45.00"): ("", "")}


@pytest.mark.parametrize("value,party", [
    ("-", ("6222000000000000208", "记乙")), ("无", ("6222000000000000208", "记乙")), ("0", ("6222000000000000208", "记乙")),
    ("6217****0307", ("6217****0307", "")), ("NRA6217000000000307", ("NRA6217000000000307", ""))])
def test_one_cell_that_is_no_account_changes_no_other_row(client, make_case, value, party):
    rows = [list(row) for row in PAIRED]
    rows[1][C_HEAD.index("对方交易账号")] = value
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *rows))
    found = parties(client, case, view)
    # A masked number is kept apart as in any other counterparty column.
    assert found[("out", "300.50")][0].split("·")[0] == party[0] and found.pop(("out", "300.50"))[1] == party[1]
    assert found == {key: value for key, value in PAIRED_PARTIES.items() if key != ("out", "300.50")}
    rows = [list(row) for row in PAIRED]
    rows[0][C_HEAD.index("对方记账账号")] = value
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *rows))
    assert parties(client, case, view) == PAIRED_PARTIES


@pytest.mark.parametrize("value", ["-", "无", "/", "0", "null", "6217000000000000406"])
def test_a_name_cell_that_names_nobody_changes_no_other_row(client, make_case, value):
    rows = [list(row) for row in PAIRED]
    rows[2][C_HEAD.index("对方交易账号名")] = value
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *rows))
    assert parties(client, case, view) == {**PAIRED_PARTIES, ("in", "100.50"): ("6217000000000000406", "")}


def test_rows_all_read_by_the_booked_account_keep_its_names(client, make_case):
    rows = [list(row) for row in PAIRED]
    for row in rows:
        row[C_HEAD.index("对方交易账号")] = row[C_HEAD.index("对方交易账号名")] = ""
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *rows))
    assert parties(client, case, view) == {("in", "1200.00"): ("6222000000000000109", "记甲"), ("out", "300.50"): ("6222000000000000208", "记乙"),
                                           ("in", "100.50"): ("", ""), ("out", "45.00"): ("", "")}


@pytest.mark.parametrize("same", ["对方交易账号", "对方记账账号", None])
@pytest.mark.parametrize("heading", ["对方账号", "对方账户"])
@pytest.mark.parametrize("split", [True, False])
def test_a_third_counterparty_account_is_not_contradicted_by_the_pair(client, make_case, same, heading, split):
    money = ["借方发生额", "贷方发生额"] if split else ["交易金额", "收付标志"]
    head = ["本方账号", "交易日期", *money, "对方记账账号", "对方记账账号名", "对方交易账号", "对方交易账号名", heading]
    pair = ["6222000000000000208", "记甲", "6217000000000000307", "交甲"]
    third = pair[head[4:8].index(same)] if same else "6217000000000000505"
    rows = [[OWN, f"2024-01-0{day}", *(["0.00", amount] if split else [amount, "进"]), *pair, third]
            for day, amount in ((3, "100.00"), (4, "200.00"))]
    summary, case, view = read(client, make_case, tsv(head, *rows))
    assert summary["accepted"] == 2
    assert parties(client, case, view) == {("in", "100.00"): (third, ""), ("in", "200.00"): (third, "")}


def test_a_partner_column_read_before_keeps_its_names(client, make_case):
    head = ["本方账号", "交易日期", "借方发生额", "贷方发生额", "对方账号", "往来单位", "对方客户名"]
    rows = [[OWN, "2024-01-03", "0.00", "1200.00", "20010000000000000026", "合成甲", ""],
            [OWN, "2024-01-04", "300.50", "0.00", "20010000000000000042", "合成乙", "合成乙"]]
    _summary, case, view = read(client, make_case, tsv(head, *rows))
    assert {name for _account, name in parties(client, case, view).values()} == {"合成甲", "合成乙"}


@pytest.mark.parametrize("change,expected", [
    ({"summary": "交易备注"}, PAIRED_PARTIES),
    ({"counter_account": "对方记账账号"}, {("in", "1200.00"): ("6222000000000000109", "记甲"), ("out", "300.50"): ("6222000000000000208", "记乙"),
                                     ("in", "100.50"): ("", ""), ("out", "45.00"): ("", "")})])
def test_a_changed_column_keeps_account_and_name_together(client, make_case, change, expected):
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *PAIRED))
    ready = (view.get("ready_evidence") or view.get("layout_review") or {}).get("revision")
    response = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": {**view["mapping"], **change}, **({"ready_revision": ready} if ready else {})})
    assert response.status_code == 200, response.text
    assert parties(client, case, response.json()) == expected


def test_a_changed_column_keeps_the_time_to_the_second(client, make_case):
    _summary, case, view = read(client, make_case, tsv(E_HEAD, *E_ROWS))
    ready = (view.get("ready_evidence") or view.get("layout_review") or {}).get("revision")
    again = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={
        "mode": view["mode"], "mapping": {**view["mapping"], "summary": "交易备注"}, **({"ready_revision": ready} if ready else {})})
    assert again.status_code == 200, again.text
    assert booked(client, case, again.json())[("in", "1200.00")]["trade_time"] == "2024-01-03 10:11:12"


@pytest.mark.parametrize("flags", [("1", "1", "1", "1"), ("0", "1", "0", "1"), ("9", "8", "7", "6"), ("1", "2", "1", "2")])
@pytest.mark.parametrize("reversal,state", [("0", "0"), ("1", "1"), ("2", "9")])
@pytest.mark.parametrize("balances", [True, False])
def test_codes_no_rule_can_read_leave_the_columns_their_direction(client, make_case, flags, reversal, state, balances):
    rows = []
    for row, flag in zip(D_ROWS, flags):
        row = [*row[:9], flag, *row[10:]]
        row[D_HEAD.index("冲补标志")], row[D_HEAD.index("记录状态")] = reversal, state
        row[D_HEAD.index("账户余额")] = row[D_HEAD.index("账户余额")] if balances else ""
        rows.append(row)
    summary, case, view = read(client, make_case, tsv(D_HEAD, *rows, cut=6))
    assert summary["accepted"] == 4, summary["reason_counts"]
    assert set(booked(client, case, view)) == MONEY


def test_a_time_written_twice_is_the_one_to_the_second(client, make_case):
    _summary, case, view = read(client, make_case, tsv(E_HEAD, *E_ROWS))
    assert not view["table_summary"].get("question_counts")
    assert sorted(flow["trade_time"] for flow in booked(client, case, view).values()) == [
        "2024-01-03 10:11:12", "2024-01-04 11:11:12", "2024-01-05 09:11:12", "2024-01-06 13:11:00"]


@pytest.mark.parametrize("minute", ["2024/1/03 10:12", "2024/1/04 10:11"])
def test_two_times_that_differ_count_and_ask(client, make_case, minute):
    rows = [e_row("2024-01-03", "10:11:12", minute, 1, "0.00", "1200.00", "1200.00"), *E_ROWS[1:]]
    summary, case, view = read(client, make_case, tsv(E_HEAD, *rows))
    assert summary["accepted"] == 4 and summary["question_counts"] == {table_structure_reading.TIME_QUESTION_FIELD: 1}
    assert booked(client, case, view)[("in", "1200.00")]["trade_time"] == "2024-01-03 10:11:12"
    records = client.get(f"/api/v1/cases/{case}/imports/{view['import_id']}/records").json()["items"]
    [marked] = [record for record in records if table_structure_reading.TIME_QUESTION_FIELD in record["details"]]
    assert marked["source_row"] == 2
    assert json.loads(marked["details"][table_structure_reading.TIME_QUESTION_FIELD]) == [{"column": 3, "value": minute}]


def test_the_day_may_be_written_only_beside_the_minute(client, make_case):
    head, rows = E_HEAD[1:], [row[1:] for row in E_ROWS]
    _summary, case, view = read(client, make_case, tsv(head, *rows))
    assert booked(client, case, view)[("in", "1200.00")]["trade_time"] == "2024-01-03 10:11:12"


def test_a_day_written_only_beside_another_minute_is_no_day_of_the_clock(client, make_case):
    rows = [e_row("", "00:00:01", "2024/1/04 23:59", 1, "0.00", "1200.00", "1200.00")[1:], *(row[1:] for row in E_ROWS[1:])]
    summary, case, view = read(client, make_case, tsv(E_HEAD[1:], *rows))
    assert summary["accepted"] == 4 and summary["question_counts"] == {table_structure_reading.TIME_QUESTION_FIELD: 1}
    assert booked(client, case, view)[("in", "1200.00")]["trade_time"] == "2024-01-04 23:59:00"


def test_times_of_two_names_are_two_statements(client, make_case):
    head = [*E_HEAD[:2], "交易日期时间", *E_HEAD[3:]]
    rows = [e_row("2024-01-03", "10:11:12", "2024/1/03 10:12", 1, "0.00", "1200.00", "1200.00"), *E_ROWS[1:]]
    summary, *_ = read(client, make_case, tsv(head, *rows))
    assert not summary.get("question_counts")


def test_an_earlier_reading_reads_as_it_did():
    # A time written on the minute is the same in both columns, by the earlier reading too.
    for content, before in ((tsv(A_HEAD, *A_ROWS), 0), (tsv(E_HEAD, *E_ROWS), 1)):
        for version, kept in ((10, before), (True, 4)):
            plan = table_import.parse(io.BytesIO(content), suffix=".tsv", profile=table_import.VOUCHER_REFERENCE_PROFILE,
                                      _structure_reading=version)
            assert plan["stats"]["accepted"] == kept


@pytest.mark.parametrize("content,before,money", [
    (tsv(A_HEAD, *A_ROWS, cut=1), 0, A_MONEY), (tsv(A_HEAD, *A_ROWS), 0, A_MONEY), (tsv(C_HEAD, *C_ROWS, cut=2), 0, MONEY),
    (tsv(D_HEAD, *D_ROWS, cut=6), 0, MONEY), (tsv(E_HEAD, *E_ROWS), 1, MONEY), (encoded(split_clock()), 3, None)],
    ids=["A", "A whole", "C", "D", "E", "short tab"])
def test_an_upgrade_books_what_was_left_out_and_reverts(client, database, make_case, monkeypatch, content, before, money):
    with monkeypatch.context() as former:
        for reading in ("cut_tails_and_twin_headings", "exported_codes"):
            former.setattr(table_structure_reading, reading, lambda: False)
        summary, case, view = read(client, make_case, content)
        assert summary["accepted"] == before
        assert len(booked(client, case, view)) == before
    # The source as v10 registered it.
    database.x("update import_sources set readings_json=replace(readings_json,?,?) where case_id=?",
               [table_structure_reading.POLICY, "table-structure-reading-v10", case])
    [request] = database.q_raw("select request_json from import_sessions where case_id=?", [case])
    database.x("update import_sessions set request_json=? where case_id=?",
               [json.dumps({**json.loads(request["request_json"]), imports.GENERATION_KEY: 30}), case])
    upgrade_reread.run_pending()

    def current():
        items = client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"]
        return {("in" if flow["payee_account"] in {OWN, CARD} else "out", flow["amount"]) for flow in items}
    state = status(client, case)
    if not before:
        # Nothing was mapped then: what the new reading maps waits for the user, as for any changed mapping.
        assert [item["reason"] for item in state["needs_review"]] == ["reread_needs_review"] and not current()
        return
    assert current() == money if money else len(current()) == 4
    assert state["revert_available"] and revert_current(client, case).status_code == 200
    assert len(current()) == before


def test_a_package_carries_the_reading(client, make_case):
    _summary, case, view = read(client, make_case, tsv(C_HEAD, *C_ROWS, cut=2))
    booked(client, case, view)
    pack = client.get(f"/api/cases/{case}/export").raise_for_status().content
    response = client.post("/api/cases/import", files={"file": ("合成.fundcase", pack)})
    assert response.status_code == 200, response.text
    assert client.get(f"/api/v1/cases/{response.json()['case_id']}/flows").json()["total"] == 4


OTHER_PARTY = "20010000000000000034"
FEEDBACK = ["查询账号", "查询卡号", "借贷标志", "币种", "交易金额", "交易余额", "交易时间", "交易对方账号", "交易对方卡号", "交易是否成功"]
QUERIED = "6222000000000019"


def _fed(day, flag, amount, balance, party, *end):
    return [OWN, QUERIED, flag, "人民币", amount, balance, f"2024-01-0{day} 10:00:00", party, "", "成功", *end]


BLANK_ENDS = {   # what is lost is blank in every row above, and the file ends without a line end
    "a teller number, newest first": (
        [*FEEDBACK, "交易柜员号", "交易渠道", "备注"],
        [_fed(5, "出", "50.00", "850.00", PARTY, "1000011", "", ""), _fed(4, "出", "100.00", "900.00", PARTY, "1000012", "", "")],
        _fed(3, "进", "1000.00", "1000.00", OTHER_PARTY, "1000013"), []),
    "whether it succeeded, oldest first": (
        [*FEEDBACK, "对方IP", "MAC"], [_fed(3, "进", "1000.00", "1000.00", PARTY, "", ""), _fed(4, "出", "100.00", "900.00", PARTY, "", "")],
        _fed(5, "出", "50.00", "850.00", OTHER_PARTY), []),
    "a card of the owner, no balance going on": (
        [*FEEDBACK, "本方卡号", "", ""], [_fed(3, "进", "1000.00", "7.00", PARTY, QUERIED, "", ""), _fed(4, "出", "100.00", "5.00", "", QUERIED, "", "")],
        _fed(5, "出", "50.00", "3.00", PARTY, "6222000000000027"), ["balance"]),
    "a note and columns without a name": (
        [*WHOLE, "备注", "", ""], [["2024-01-03", OWN, "贷", "1000.00", "1000.00", "AB01", "", ""], ["2024-01-04", OWN, "借", "100.00", "900.00", "AB02", "", ""]],
        ["2024-01-05", OWN, "借", "50.00", "999.00", "AB03"], ["balance"]),
    "a summary shorter than some": (
        [*WHOLE, "摘要", "交易备注"], [["2024-01-03", OWN, "贷", "1000.00", "1000.00", "转账汇入一二三四", ""], ["2024-01-04", OWN, "借", "100.00", "900.00", "消费", ""]],
        ["2024-01-05", OWN, "借", "50.00", "850.00", "费用"], [])}


@pytest.mark.parametrize("end", ["", "\n"])
@pytest.mark.parametrize("case", BLANK_ENDS)
def test_a_last_record_that_lost_only_its_blank_end_is_counted(case, end):
    head, rows, last, doubts = BLANK_ENDS[case]
    record, booked_row = _last_record(head, rows, last, end)
    assert record["disposition"] == "accepted" and str(booked_row["amount"]) in last
    if "交易对方账号" in head:
        assert last[7] in {booked_row["payer_account"], booked_row["payee_account"]}
    assert json.loads(record["details"].get("cut_tail_question", "{}")).get("doubts", []) == doubts


def test_a_last_cell_shorter_than_those_above_is_left_blank_and_asked_about():
    rows = [[*_fed(3, "进", "1000.00", "1000.00", PARTY, "本人转账", "")], [*_fed(4, "出", "100.00", "900.00", PARTY, "消费支出", "")]]
    for last, field, place in ((_fed(5, "出", "50.00", "850.00", PARTY, "费"), "summary", 11), (_fed(5, "出", "50.00", "850.00", PARTY[:9])[:8], "payee_account", 8)):
        above = rows if place == 11 else [[*row[:8], "", "", "", ""] for row in rows]
        record, booked_row = _last_record([*FEEDBACK, "摘要", "备注"], above, last, "")
        assert (str(booked_row["amount"]), booked_row[field]) == ("50.00", "")
        assert json.loads(record["details"]["cut_tail_question"])["doubts"] == ["cell"]
        assert f"文件在第 {place} 列结束" in json.dumps(record["details"], ensure_ascii=False)


def test_rows_that_stand_a_column_right_of_their_headings_are_held_and_told_so():
    # The certificate's number then stands under 账号, as an account might.
    head = ["客户号", "客户名称", "证件号码", "账号", "交易日期", "交易时间", "借贷标志", "现转", "交易金额", "账户余额", "对手账号", "", ""]
    row = ["", "", "合成甲", "110000199001010011", OWN, "20240105", "102030", "借", "转", "10.00", "90.00", PARTY]
    plan = table_import.parse(tsv(head, [*row, ""], [*row, ""], row, end=""), suffix=".tsv", _structure_reading=True, _amount_sign=True,
                              _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True)
    held_rows = [record for record in plan["records"] if record["disposition"] == "unresolved"]
    assert plan["rows"] == [] and [record["source_row"] for record in held_rows] == [2, 3, 4]
    assert all("与表头错开一列" in record["details"]["reason"] and json.loads(record["details"]["cut_tail_question"])["shift"] == 1 for record in held_rows)


NEVER = ["", ""]   # columns no row above writes
NEW_AT_THE_END = {   # a cell is missing further left and the last one stands in a column no row above writes
    "a fee missing, no balance": (
        ["交易时间", "本方账号", "对方账号", "收付标志", "手续费", "交易金额", "汇率", "积分", "备注"],
        [["2024-01-03 10:00:00", OWN, PARTY, "出", "1.00", "10.00", "1.00", *NEVER], ["2024-01-04 10:00:00", OWN, PARTY, "出", "1.00", "20.00", "1.00", *NEVER]],
        ["2024-01-05 10:00:00", OWN, PARTY, "出", "5.00", "1.00", "3.00"]),
    "a fee missing between payer and payee": (
        ["交易时间", "付款账号", "收款账号", "手续费", "交易金额", "汇率", "积分", "备注"],
        [["2024-01-03 10:00:00", OWN, PARTY, "1.00", "10.00", "1.00", *NEVER], ["2024-01-04 10:00:00", OWN, PARTY, "1.00", "20.00", "1.00", *NEVER]],
        ["2024-01-05 10:00:00", OWN, PARTY, "5.00", "1.00", "3.00"]),
    "the amount missing and a frozen amount written": (
        [*WHOLE, "可用余额", "冻结金额", "备注"], _with(OLDEST_FIRST, ["1000.00", *NEVER], ["950.00", *NEVER]), ["2024-01-05", OWN, "借", "900.00", "900.00", "3.00"])}


@pytest.mark.parametrize("end", ["", "\n"])
@pytest.mark.parametrize("case", NEW_AT_THE_END)
def test_a_column_first_written_at_the_end_proves_no_blank_end(case, end):
    record, _row = _last_record(*NEW_AT_THE_END[case], end)
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "row_width")


@pytest.mark.parametrize("end", ["", "\n"])
def test_a_serial_number_moved_into_the_counterparty_is_given_to_nobody(end):
    rows = _with(OLDEST_FIRST, [PARTY, "555000111", "10011", *NEVER], [PARTY, "555000112", "10012", *NEVER])
    record, booked_row = _last_record([*WHOLE, "对方账号", "流水号", "柜员号", "终端号", "备注"], rows, [*OLDEST_LAST, "555000113", "10013", "70001"], end)
    assert (str(booked_row["amount"]), booked_row["payee_account"]) == ("50.00", "")
    assert "可能是右边移来的" in json.dumps(record["details"], ensure_ascii=False)


@pytest.mark.parametrize("above, last, taken", [
    (("123456789", PARTY), OTHER_PARTY[:12], False), (("123456789", PARTY), OTHER_PARTY[:17], False), (("6222000000000019", PARTY), OTHER_PARTY[:16], False),
    ((PARTY, PARTY), OTHER_PARTY, True), (("123456789", PARTY), PARTY, True)])
def test_an_account_the_end_of_the_file_may_have_cut_is_given_to_nobody(above, last, taken):
    rows = _with(OLDEST_FIRST, [above[0], *NEVER], [above[1], *NEVER])
    record, booked_row = _last_record([*WHOLE, "对方账号", "备注", ""], rows, [*OLDEST_LAST, last], "")
    assert (str(booked_row["amount"]), booked_row["payee_account"]) == ("50.00", last if taken else "")
    assert ("cut_tail_question" in record["details"]) is not taken


@pytest.mark.parametrize("last, end", [("3", "\n"), ("3", ""), ("10013", "\n")])
def test_a_short_number_moved_to_the_end_is_no_counterparty_account(last, end):
    rows = _with(OLDEST_FIRST, ["S1", PARTY, *NEVER], ["S2", PARTY, *NEVER])
    record, booked_row = _last_record([*WHOLE, "流水号", "对方账号", "积分", "备注"], rows, [*OLDEST_LAST, "S3", last], end)
    assert (str(booked_row["amount"]), booked_row["payee_account"]) == ("50.00", "") and "cut_tail_question" in record["details"]


@pytest.mark.parametrize("last", ["交易", "已撤", "未成"])
def test_a_state_as_long_as_those_above_may_still_be_a_longer_one_cut(last):
    """Newest first the balance goes on by the row above's amount, which says nothing of this row."""
    rows = _with(NEWEST_FIRST, ["成功", *NEVER], ["成功", *NEVER])
    record, _row = _last_record([*WHOLE, "交易状态", "备注", ""], rows, [*NEWEST_LAST, last], "")
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "row_width")
    assert _last_record([*WHOLE, "交易状态", "备注", ""], rows, [*NEWEST_LAST, "成功"], "")[0]["disposition"] == "accepted"
    # Two payments alike: the balance may have moved by the one above alone.
    alike = [*NEWEST_LAST[:3], "100.00", "800.00", last]
    assert _last_record([*WHOLE, "交易状态", "备注", ""], rows, alike, "")[0]["reason_code"] == "row_width"
    # Nor does it tell more where the balance stands before the amount.
    def turned(cells):
        return [*cells[:3], cells[4], cells[3], *cells[5:]]
    assert _last_record(turned([*WHOLE, "交易状态", "备注", ""]), [turned(row) for row in rows], turned(alike), "")[0]["reason_code"] == "row_width"


@pytest.mark.parametrize("heading, above, last", [
    ("交易状态", ("成功", "成功"), "失"), ("交易是否成功", ("交易成功", "交易成功"), "交易失"), ("交易状态", ("成功退回", "成功"), "成功"), ("冲正标志", ("正常", "正常"), "已")])
def test_a_state_the_end_of_the_file_may_have_cut_holds_the_row(heading, above, last):
    rows = _with(OLDEST_FIRST, [above[0], *NEVER], [above[1], *NEVER])
    record, _row = _last_record([*WHOLE, heading, "备注", ""], rows, [*OLDEST_LAST[:4], "950.00", last], "")
    assert (record["disposition"], record["reason_code"]) == ("unresolved", "row_width")


def test_a_day_left_out_beside_the_posting_day_is_no_moved_row():
    plan = table_import.parse(tsv(["交易日期", "记账日期", "本方账号", "借贷标志", "交易金额", "余额"], ["2024-01-03", "2024-01-03", OWN, "贷", "10.00", "10.00"],
                                  ["", "2024-01-04", OWN, "", "", "10.00"]), suffix=".tsv", _structure_reading=True, _amount_sign=True,
                              _auto_event_profile=True, _retain_physical_csv=True, _ordinary_source_posting=True)
    assert "错开一列" not in json.dumps(plan["records"][-1]["details"], ensure_ascii=False)


NAMED = ["客户名称", "证件号码", "账号", "交易日期", "交易时间", "借贷标志", "交易金额", "账户余额", "对手账号", "对手户名", "摘要", "备注"]


def _last(plan):
    record = plan["records"][-1]
    [row] = [row for row in plan["rows"] if row["_source_row"] == record["record_no"]] or [None]
    return record, row


@pytest.mark.parametrize("clock", ["3", "100000", ""])
@pytest.mark.parametrize("flag,balance", [("出", "70.00"), ("贷", "55.00")])
@pytest.mark.parametrize("nameless", [1, 221])
def test_a_row_of_every_named_column_lost_no_cell(clock, flag, balance, nameless):
    """The header goes on in columns without a name, which hold nothing: the last record is whole without them."""
    def line(day, clock, flag, balance, note):
        return ["甲", "X1", OWN, f"2024010{day}", clock, flag, "20.00", balance, "20010000000000000026", "乙", "转账", note]
    rows = [NAMED + [""] * nameless, line(3, "100000", "贷", "110.00", "ab12") + [""] * nameless,
            line(4, "110000", "借", "90.00", "ab13") + [""] * nameless, line(5, clock, flag, balance, "ab14")]
    plan = table_import.parse("\r\n".join("\t".join(row) for row in rows).encode(), suffix=".tsv", _auto_event_profile=True,
                              _structure_reading=True, _amount_sign=True)
    record, row = _last(plan)
    assert record["reason_code"] == "transaction_valid" and (str(row["amount"]), str(row["trade_time"])[:10]) == ("20.00", "2024-01-05")
    assert (row["payer_account"] if flag == "出" else row["payee_account"]) == OWN
    # A named column left out is another matter: which one, no cell says.
    rows[-1] = rows[-1][1:]
    plan = table_import.parse("\r\n".join("\t".join(row) for row in rows).encode(), suffix=".tsv", _auto_event_profile=True,
                              _structure_reading=True, _amount_sign=True)
    assert _last(plan)[1] is None


def test_a_counterparty_number_of_another_length_is_taken_from_a_cut_row():
    head = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "交易对方账号", "交易对方卡号", "摘要", "附言", "网点", "柜员"]
    def line(day, flag, balance, party):
        return [f"2024-01-0{day} 10:00:00", OWN, flag, "20.00", balance, party, "", "转账", "", "", ""]
    rows = [head, line(3, "贷", "110.00", "12345678901234567"), line(4, "借", "90.00", "1234567890123456789"),
            line(5, "借", "70.00", "1234567890123")[:8]]
    plan = table_import.parse("\r\n".join("\t".join(row) for row in rows).encode(), suffix=".tsv", _auto_event_profile=True,
                              _structure_reading=True, _amount_sign=True)
    assert _last(plan)[1]["payee_account"] == "1234567890123"


@pytest.mark.parametrize("head,first,second,last,expected", [
    (["收付标志", "交易金额", "余额"], ["贷", "50.00", "110.00"], ["借", "20.00", "90.00"], ["贷", "90.00", "90.00"], "in"),
    (["收付标志", "交易金额", "余额"], ["贷", "50.00", "110.00"], ["借", "20.00", "90.00"], ["借", "20.00", "20.00"], "out"),
    (["收入金额", "支出金额", "余额"], ["50.00", "", "110.00"], ["", "20.00", "90.00"], ["20.00", "", "500.00"], "in"),
    (["收入金额", "支出金额", "余额"], ["50.00", "", "110.00"], ["", "20.00", "90.00"], ["", "20.00", "20.00"], "out")])
@pytest.mark.parametrize("nameless", [1, 221])
@pytest.mark.parametrize("newline", ["\r\n", ""])
def test_a_row_of_every_named_column_counts_whatever_its_amounts(head, first, second, last, expected, nameless, newline):
    names = ["交易时间", "本方账号", *head, "对方账号", "摘要"]
    rows = [names + [""] * nameless, *([f"2024-01-0{day} 10:00:00", OWN, *money, "20010000000000000026", "转账"]
                                       + ([""] * nameless if day < 5 else []) for day, money in ((3, first), (4, second), (5, last)))]
    plan = table_import.parse(("\r\n".join("\t".join(row) for row in rows) + newline).encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    row = _last(plan)[1]
    assert str(row["amount"]) == max(last[:2], key=len) and (row["payee_account"] == OWN) == (expected == "in")


@pytest.mark.parametrize("card", ["", "6217000000000000011"])
def test_the_bureaus_reply_keeps_the_account_that_was_asked_for(card):
    """Its template writes 查询帐号, which is 查询账号."""
    from app import table_source_roles
    names = [name for name in table_source_roles._TRANSACTION_QUERY_ONLY]
    values = {"查询帐号": OWN, "查询卡号": card, "交易时间": "", "借贷标志": "", "交易金额": "", "交易余额": "", "币种": "人民币",
              "交易对方账卡号": "20010000000000000026", "交易对方名称": "乙", "查询反馈结果": "成功"}
    lines = []
    for day, flag, balance in ((3, "进", "110.00"), (4, "出", "90.00"), (5, "出", "70.00")):
        row = {**values, "交易时间": f"2024-01-0{day} 10:00:00", "借贷标志": flag, "交易金额": "20.00", "交易余额": balance}
        lines.append(",".join(row.get(name, "") for name in names))
    read = [table_import.parse("\n".join([",".join(heads), *lines]).encode(), suffix=".csv", _auto_event_profile=True,
                               _structure_reading=True, _amount_sign=True)["rows"]
            for heads in (names, [name.replace("帐", "账") for name in names])]
    assert [row["self_account"] for row in read[0]] == [OWN] * 3
    assert [(row["payer_account"], row["payee_account"]) for row in read[0]] == [(row["payer_account"], row["payee_account"]) for row in read[1]]


def test_the_reading_before_the_open_currencies_holds_what_it_held():
    head = "交易时间,本方账号,对方账号,收付标志,交易金额,余额,币种,币种名称"
    for code, name in (("01", "人民币"), ("14", "美元")):
        rows = [f"2024-01-0{day} 10:00:00,{OWN},20010000000000000026,贷,10.00,{day}0.00,{code},{name}" for day in (3, 4, 5)]
        old, new = (table_import.parse("\n".join([head, *rows]).encode(), suffix=".csv", _structure_reading=version) for version in (12, True))
        # 01 beside 人民币 was proved then as now.
        assert (len(old["rows"]), len(new["rows"])) == (3 if name == "人民币" else 0, 3)


@pytest.mark.parametrize("head,first,second,last", [
    (["收付标志", "交易金额", "余额"], ["贷", "50.00", "110.00"], ["借", "20.00", "90.00"], ["贷", "10.00", "100.00"]),
    (["收入金额", "支出金额", "余额"], ["50.00", "", "110.00"], ["", "20.00", "90.00"], ["10.00", "", "100.00"]),
    (["收入金额", "支出金额", "余额"], ["50.00", "", "110.00"], ["", "20.00", "90.00"], ["", "10.00", "80.00"])])
@pytest.mark.parametrize("tail", [["对方账号", "摘要"], []])
@pytest.mark.parametrize("missing", range(5))
def test_a_blank_kept_at_the_end_hides_no_cell_missing_further_left(head, first, second, last, tail, missing):
    def line(day, money):
        return [f"2024-01-0{day} 10:00:00", OWN, *money, *["20010000000000000026", "转账"][:len(tail)]]
    cut = line(5, last)
    cell = cut.pop(missing)
    rows = [["交易时间", "本方账号", *head, *tail, ""], line(3, first) + [""], line(4, second) + [""], cut + [""]]
    plan = table_import.parse(("\r\n".join("\t".join(row) for row in rows) + "\r\n").encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    assert _last(plan)[1] is None, cell


NOTED = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "对方账号", "对方户名", "备注"]


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("balance", ["80.00", "500.00"])
@pytest.mark.parametrize("missing", [None, 0, 1, 2, 3, 4])
def test_a_row_that_lost_its_note_counts_and_a_moved_one_waits(split, balance, missing):
    head = [name for name in NOTED if name != "收付标志"] if split else NOTED
    if split:
        head = [*head[:2], "收入金额", "支出金额", *head[3:]]
    def line(day, way, money, balance):
        sides = [money, ""] if way == "贷" else ["", money]
        return [f"2024-01-0{day} 10:00:00", OWN, *(sides if split else [way, money]), balance, "20010000000000000026", "乙", "货款"]
    rows = [head, line(3, "贷", "50.00", "110.00"), line(4, "借", "20.00", "90.00"), line(5, "借", "10.00", balance)[:-1]]
    if missing is not None:
        del rows[-1][missing]
    plan = table_import.parse(("\r\n".join("\t".join(row) for row in rows) + "\r\n").encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    record, row = _last(plan)
    if missing is None:
        assert (str(row["amount"]), row["payer_account"]) == ("10.00", OWN)
        assert (table_structure_reading.TAIL_QUESTION_FIELD in record["details"]) == (balance == "500.00")
    else:
        assert row is None


@pytest.mark.parametrize("note", ["交易状态", "手续费", "币种"])
def test_a_column_that_counts_is_no_note(note):
    def line(day, money, balance, last):
        return [f"2024-01-0{day} 10:00:00", OWN, "借", money, balance, "20010000000000000026", "乙", last]
    word = {"交易状态": "成功", "手续费": "1.00", "币种": "美元"}[note]
    rows = [[*NOTED[:-1], note], line(3, "50.00", "110.00", word), line(4, "20.00", "90.00", word), line(5, "10.00", "500.00", "")[:-1]]
    plan = table_import.parse(("\r\n".join("\t".join(row) for row in rows) + "\r\n").encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    record, row = _last(plan)
    assert row is None or table_structure_reading.TAIL_QUESTION_FIELD in record["details"]


@pytest.mark.parametrize("name", ["摘要", "手续费", "交易状态"])
def test_a_last_column_never_written_before_may_be_cut(name):
    """The file ends inside its last cell, and no row above shows how long one is."""
    def line(day, flag, money, balance, last=""):
        return [f"2024-01-0{day} 10:00:00", OWN, flag, money, balance, last]
    rows = [["交易时间", "本方账号", "收付标志", "交易金额", "余额", name, ""], line(3, "贷", "50.00", "110.00") + [""],
            line(4, "借", "20.00", "90.00") + [""], line(5, "贷", "10.00", "100.00", "转账")]
    plan = table_import.parse("\r\n".join("\t".join(row) for row in rows).encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    assert len(plan["rows"]) >= 2 and all(str(row["amount"]) in {"50.00", "20.00", "10.00"} for row in plan["rows"])


@pytest.mark.parametrize("head,rows", [
    (["交易时间", "本方账号", "余额", "支出金额", "收入金额", "对方户名", "摘要", "备注"],
     [["110.00", "", "50.00", "乙行", "转账", "x"], ["90.00", "20.00", "", "乙行", "转账", "x"], ["120.30", "30.30", "", "结息"]]),
    (["交易时间", "本方账号", "收付标志", "交易金额", "余额", "手续费", "对方账号", "对方户名", "摘要", "备注"],
     [["贷", "50.00", "110.00", "0.00", "20010000000000000026", "乙", "转账", "货款"],
      ["借", "20.00", "90.00", "0.00", "20010000000000000026", "乙", "转账", "货款"], ["贷", "120.30", "0.00", "", "", "结息"]])])
def test_interest_without_a_counterparty_does_not_hide_a_missing_cell(head, rows):
    lines = [head, *([f"2024-01-0{day} 10:00:00", OWN, *row] for day, row in enumerate(rows, 3))]
    plan = table_import.parse(("\r\n".join(map("\t".join, lines)) + "\r\n").encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    assert _last(plan)[1] is None


def _open_end(head, rows):
    plan = table_import.parse("\r\n".join(",".join(row) for row in (head, *rows)).encode(), suffix=".csv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    record, row = _last(plan)
    return row, table_structure_reading.TAIL_QUESTION_FIELD in record["details"]


@pytest.mark.parametrize("last,amount,asked", [
    ("10.00", "10.00", False), ("10", None, True), ("10.0", None, True), ("1", None, True)])
@pytest.mark.parametrize("balance", ["500.00", ""])
def test_an_amount_broken_off_at_the_end_of_the_file_waits(last, amount, asked, balance):
    head = ["交易时间", "本方账号", "余额", "收付标志", "交易金额"]
    line = lambda day, balance, flag, money: [f"2024-01-0{day} 10:00:00", OWN, balance, flag, money]
    row, question = _open_end(head, [line(3, "110.00", "贷", "50.00"), line(4, "90.00", "借", "20.00"), line(5, balance, "借", last)])
    assert (row and str(row["amount"]), question) == (amount, asked)


def test_what_the_balances_prove_is_not_broken_off():
    head = ["交易时间", "本方账号", "余额", "收付标志", "交易金额"]
    line = lambda day, balance, flag, money: [f"2024-01-0{day} 10:00:00", OWN, balance, flag, money]
    rows = [line(3, "110.00", "贷", "50.00"), line(4, "90.00", "借", "20.00")]
    row, question = _open_end(head, [*rows, line(5, "80.00", "借", "10")])
    assert (str(row["amount"]), question) == ("10", False) or row["amount"] == 10 and not question
    # Whole sums: the balances write this one longer.
    rows = [line(3, "110", "贷", "50"), line(4, "90", "借", "20")]
    assert _open_end(head, [*rows, line(5, "60", "借", "3")]) == (None, True)
    assert _open_end(head, [*rows, line(5, "60", "借", "30")])[0]["amount"] == 30
    assert _open_end(head, [*rows, line(5, "300", "借", "7")])[0]["amount"] == 7


@pytest.mark.parametrize("last,kept,asked", [("80.00", "80.00", False), ("80", "80", False), ("8", None, True), ("500", None, True), ("500.00", "500.00", False)])
def test_a_balance_broken_off_is_left_out_and_the_row_counts(last, kept, asked):
    head = ["交易时间", "本方账号", "收付标志", "交易金额", "余额"]
    line = lambda day, flag, money, balance: [f"2024-01-0{day} 10:00:00", OWN, flag, money, balance]
    row, question = _open_end(head, [line(3, "贷", "50.00", "110.00"), line(4, "借", "20.00", "90.00"), line(5, "借", "10.00", last)])
    assert row["amount"] == 10 and row["payer_account"] == OWN and question == asked
    assert row["balance"] is None if kept is None else float(row["balance"]) == float(kept)


@pytest.mark.parametrize("last,counted,asked", [(OWN, True, False), (OWN[:9], False, True), ("30010000000000000099", True, False)])
def test_an_own_account_broken_off_waits(last, counted, asked):
    head = ["交易时间", "收付标志", "交易金额", "余额", "本方账号"]
    line = lambda day, flag, money, balance, own: [f"2024-01-0{day} 10:00:00", flag, money, balance, own]
    row, question = _open_end(head, [line(3, "贷", "50.00", "110.00", OWN), line(4, "借", "20.00", "90.00", OWN), line(5, "借", "10.00", "80.00", last)])
    assert (bool(row), question) == (counted, asked)


@pytest.mark.parametrize("last,taken,asked", [("20010000000000000026", "20010000000000000026", False), ("2001000000", "", True), ("95588", "95588", False)])
def test_a_counterparty_broken_off_is_left_out(last, taken, asked):
    head = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "对方账号"]
    line = lambda day, flag, money, balance, party: [f"2024-01-0{day} 10:00:00", OWN, flag, money, balance, party]
    row, question = _open_end(head, [line(3, "贷", "50.00", "110.00", "20010000000000000026"), line(4, "借", "20.00", "90.00", "20010000000000000026"),
                                     line(5, "借", "10.00", "80.00", last)])
    assert (row["payee_account"], question) == (taken, asked)


def test_two_columns_of_balances_do_not_stop_the_file():
    head = ["交易时间", "本方账号", "收入金额", "支出金额", "余额", "账户余额", "对方账号", "摘要", "备注"]
    rows = [["50.00", "", "110.00", "110.00", "20010000000000000026", "转账", "x"], ["", "20.00", "90.00", "90.00", "20010000000000000026", "转账", "x"],
            ["30.30", "", "120.30", "120.30", "", "结息"]]
    lines = [head, *([f"2024-01-0{day} 10:00:00", OWN, *row] for day, row in enumerate(rows, 3))]
    plan = table_import.parse(("\r\n".join(map("\t".join, lines)) + "\r\n").encode(), suffix=".tsv",
                              _auto_event_profile=True, _structure_reading=True, _amount_sign=True)
    assert len(plan["rows"]) >= 2


FLAGGED = ["余额", "收付标志", "交易金额"]
SPLIT = ["余额", "收入金额", "支出金额"]


@pytest.mark.parametrize("head,rows,amount", [
    # Newest first the step is what the row above moved, and says nothing of this one.
    (FLAGGED, [["3186.00", "贷", "150.00"], ["3036.00", "借", "1.00"], ["3037.00", "贷", "1"]], None),
    (FLAGGED, [["400", "贷", "60"], ["340", "贷", "100"], ["240", "贷", "1"]], "1.00"),
    # The column wrote nothing above, or not in the row above.
    (SPLIT, [["110.00", "50.00", ""], ["160.00", "50.00", ""], ["130.00", "", "3"]], None),
    (SPLIT, [["110", "", "20"], ["160", "50", ""], ["130", "", "3"]], None),
    (SPLIT, [["110.00", "", "20.00"], ["160.00", "50.00", ""], ["130.00", "", "30"]], "30.00"),
    # A mark for no entry on the side that did not move.
    (SPLIT, [["110.00", "-", "20.00"], ["160.00", "50.00", "-"], ["190.00", "30.00", "-"]], "30.00"),
    (SPLIT, [["110.00", "0", "20.00"], ["160.00", "50.00", "0.00"], ["190.00", "30.00", "0"]], "30.00")])
def test_only_a_sum_that_shows_it_is_broken_off(head, rows, amount):
    row, asked = _open_end(["交易时间", "本方账号", *head], [[f"2024-01-0{day} 10:00:00", OWN, *cells] for day, cells in enumerate(rows, 3)])
    assert (row and str(row["amount"]), asked) == (amount, amount is None)


def test_the_balance_of_another_account_proves_and_denies_nothing():
    rows = [["2024-01-03 10:00:00", OWN, "110", "贷", "50"], ["2024-01-04 10:00:00", OWN, "340", "贷", "230"],
            ["2024-01-05 10:00:00", "30010000000000000099", "240", "贷", "10"]]
    row, asked = _open_end(["交易时间", "本方账号", *FLAGGED], rows)
    assert (str(row["amount"]), asked) == ("10.00", False)


@pytest.mark.parametrize("head,rows,kept", [
    (["收入金额", "支出金额", "余额"], [["60", "0", "400"], ["0", "60", "340"], ["0", "30", "31"]], False),
    (["收付标志", "交易金额", "余额"], [["贷", "60", "400"], ["贷", "100", "340"], ["贷", "30", "24"]], False),
    (["收付标志", "交易金额", "余额"], [["贷", "60.00", "400.00"], ["贷", "100.00", "340.00"], ["贷", "30.00", "240"]], True)])
def test_a_balance_broken_off_in_either_order(head, rows, kept):
    row, asked = _open_end(["交易时间", "本方账号", *head], [[f"2024-01-0{day} 10:00:00", OWN, *cells] for day, cells in enumerate(rows, 3)])
    assert row["amount"] in (30, 30) and (row["balance"] is not None, asked) == (kept, not kept)


@pytest.mark.parametrize("number,cut", [("6222****1234", "6222****12"), ("6222-0200-1111", "6222-0200"), ("NRA10010000123", "NRA1001"),
                                        ("20010000000000000026", "200100000")])
@pytest.mark.parametrize("head", ["对方账号", "对方账号/卡号", "对方账卡号"])
def test_any_writing_of_a_number_broken_off_is_left_out(number, cut, head):
    row, asked = _open_end(["交易时间", "本方账号", "收付标志", "交易金额", "余额", head],
                           [[f"2024-01-0{day} 10:00:00", OWN, *cells] for day, cells in enumerate((
                               ["贷", "50.00", "110.00", number], ["借", "20.00", "90.00", number], ["借", "10.00", "80.00", cut]), 3)])
    assert row["payee_account"] == "" and asked


@pytest.mark.parametrize("last,counted", [("2024-01-15 10:00:00", True), ("2024-01-1", False)])
def test_a_day_broken_off_waits(last, counted):
    row, asked = _open_end(["本方账号", "收付标志", "交易金额", "余额", "交易时间"],
                           [[OWN, "贷", "50.00", "110.00", "2024-01-13 10:00:00"], [OWN, "借", "20.00", "90.00", "2024-01-14 10:00:00"],
                            [OWN, "借", "10.00", "80.00", last]])
    assert (bool(row), asked) == (counted, not counted)


@pytest.mark.parametrize("cents,last,kept", [("", "3", False), (".00", "300", True)])
def test_two_rows_out_of_order_do_not_hide_a_sum_broken_off(cents, last, kept):
    rows = [["01", "贷", "1000", "500"], ["02", "借", "900", "100"], ["04", "借", "600", "120"], ["04", "借", "720", "180"], ["05", "借", "550", "50"]]
    row, asked = _open_end(["交易时间", "本方账号", "收付标志", "余额", "交易金额"],
                           [*([f"2024-01-{day} 10:00:00", OWN, flag, left + cents, moved + cents] for day, flag, left, moved in rows),
                            ["2024-01-06 10:00:00", OWN, "贷", "850" + cents, last]])
    assert (bool(row), asked) == (kept, not kept)


def test_a_move_against_the_flag_is_not_this_rows():
    row, asked = _open_end(["交易时间", "本方账号", "收付标志", "余额", "交易金额"],
                           [["2024-01-04 10:00:00", OWN, "贷", "1110", "100"], ["2024-01-03 10:00:00", OWN, "贷", "1010", "10"]])
    assert (str(row["amount"]), asked) == ("10.00", False)


@pytest.mark.parametrize("cells", [["2024/1/12", "2024/1/11", "2024/1/9"], ["2024-01-12 14:05:06", "2024-01-11 11:00:00", "2024-01-09 09:30:15"]])
def test_a_day_that_writes_no_leading_nought_is_whole(cells):
    row, asked = _open_end(["本方账号", "收付标志", "交易金额", "余额", "交易时间"],
                           [[OWN, "贷", "10.00", left, cell] for left, cell in zip(("130.00", "120.00", "110.00"), cells)])
    assert row and not asked


@pytest.mark.parametrize("text,above,cut", [
    ("2024/10/9", ["2024/10/12", "2024/10/11"], False), ("2024年10月9日", ["2024年10月11日"], False), ("2024/11/1", ["2024/10/30", "2024/10/31"], False),
    ("2024/10/1", ["2024/10/13", "2024/10/14"], True), ("2024/10/1", ["2024/10/13", "2024/10/12"], False), ("930", ["1405", "1100"], False),
    ("1/5/202", ["1/4/2024"], True), ("10:0", ["9:30", "9:31"], True), ("9:30:15", ["14:05:06", "11:00:00"], False), ("93015", ["140506", "110000"], False), ("20240105 93015", ["20240105 140506"], False),
    ("0930", ["140506", "110000"], True), ("2024-01-1", ["2024-01-13", "2024-01-14"], True), ("2024-01-15 10:0", ["2024-01-13 10:00:00"], True),
    ("2024-01-15 10:00:0", ["2024-01-13 10:00:00"], True), ("2024011", ["20240113", "20240114"], True), ("2024-01-15", ["2024-01-13 10:00:00", "2024-01-14"], False)])
def test_what_shows_that_a_day_is_cut(text, above, cut):
    assert table_import._day_cut(text, above) is cut


@pytest.mark.parametrize("head", ["账户序号", "卡序号", "子账号", "账务流水号", "交易账务流水号", "账单编号", "收款账户序号", "对方账户名称", "收款账户开户行"])
def test_a_serial_that_begins_another_is_whole(head):
    row, asked = _open_end(["交易时间", "本方账号", "收付标志", "交易金额", "余额", "对方账号", head],
                           [[f"2024-01-0{day} 10:00:00", OWN, "贷", "10.00", left, "20010000000000000026", cell]
                            for day, left, cell in ((3, "110.00", "12"), (4, "120.00", "11"), (5, "130.00", "1"))])
    assert row and not asked


@pytest.mark.parametrize("rows,kept", [
    ([["借", "1300", "300"], ["借", "1500", "200"], ["借", "2000", "5"]], False),
    ([["借", "1300", "300"], ["借", "1500", "200"], ["贷", "500", "1000"], ["借", "620", "120"], ["借", "1120", "5"]], False),
    ([["借", "1300.00", "300.00"], ["借", "1500.00", "200.00"], ["贷", "500.00", "1000.00"], ["借", "620.00", "120.00"], ["借", "1120.00", "500"]], True)])
def test_a_balance_of_what_is_owed_moves_against_the_flag(rows, kept):
    row, asked = _open_end(["交易时间", "本方账号", "收付标志", "余额", "交易金额"],
                           [[f"2024-01-0{day} 10:00:00", OWN, *cells] for day, cells in enumerate(rows, 1)])
    assert (bool(row), asked) == (kept, not kept)
    turned = [[flag, moved, left] for flag, left, moved in rows]
    turned[-1] = ["借", "500", "20" if len(rows) == 3 else "112"]
    row, asked = _open_end(["交易时间", "本方账号", "收付标志", "交易金额", "余额"],
                           [[f"2024-01-0{day} 10:00:00", OWN, *cells] for day, cells in enumerate(turned, 1)])
    assert row["balance"] is None and asked


def _wide_record(width, cells):
    row = [""] * width
    for column, cell in cells.items():
        row[column - 1] = cell
    return row


def _unproved_table():
    """42 columns, the balance going on in neither order, account numbers of other lengths above."""
    head = _wide_record(42, {
        1: "交易卡号", 2: "交易账号", 3: "交易方户名", 4: "交易方证件号码", 5: "交易时间", 6: "交易金额", 7: "交易余额", 8: "收付标志", 9: "交易币种",
        10: "交易类型", 11: "反馈时间", 12: "任务流水号", 13: "客户号", 14: "开户行", 15: "账户类别", 16: "渠道", 17: "渠道代码", 18: "交易流水号",
        19: "对手户名", 20: "交易对方账号", 21: "交易对方卡号", 22: "对手身份证号", 23: "对手开户行", 24: "对手余额", 25: "摘要说明", 26: "交易网点名称",
        27: "交易网点代码", 28: "日志号", 29: "传票号", 30: "凭证种类", 31: "凭证号", 32: "现金标志", 33: "终端号", 34: "交易是否成功", 35: "交易发生地",
        36: "商户名称", 37: "商户号", 38: "IP地址", 39: "MAC地址", 40: "交易柜员号", 41: "备注", 42: "查询反馈"})

    def line(day, flag, amount, balance, party, log):
        return _wide_record(42, {1: CARD, 3: "甲", 5: f"2024-01-0{day} 09:00:00", 6: amount, 7: balance, 8: flag, 9: "CNY", 19: "乙乙", 20: party,
                                 25: "转账", 27: "100200", 28: log, 34: "成功"})
    rows = [line(4, "进", "10.00", "110.00", "62220000000001111", "123456781"), line(1, "出", "20.00", "990.00", "6222000000000000222", "123456782"),
            line(7, "进", "5.00", "9.00", "62220000000003333", "123456783")]
    return head, rows, line(3, "出", "15.00", "80.00", "1234567890123", "123456784"), 34, 20


def _proved_table():
    """27 columns, the balance going on, the counterparty's number written as account and as card."""
    head = ["交易日期", "交易时间", "账号", "卡号", "户名", "借贷标志", "币种", "交易金额", "对手账号", "对手卡号", "交易余额", "对手户名", "对手身份证号",
            "对手开户行", "摘要", "交易网点名称", "交易是否成功", "传票号", "IP地址", "MAC地址", "对手交易余额", "交易流水号", "日志号", "终端号",
            "商户名称", "商户号", "备注"]

    def line(day, flag, amount, balance, party, name, summary, voucher, log, note):
        return _wide_record(27, {1: f"2024-01-0{day}", 2: "09:00:00", 3: CARD, 5: "甲", 6: flag, 7: "CNY", 8: amount, 9: party, 10: party, 11: balance,
                                 12: name, 15: summary, 17: "00", 18: voucher, 23: log, 27: note})
    rows = [line(3, "贷", "10.00", "110.00", "6222000000000000111", "乙乙乙", "转账", "A1234567", "123456781", "货款"),
            line(4, "借", "20.00", "90.00", "6222000000000000222", "丙丙丙", "消费", "B1234567", "123456782", "备用"),
            line(5, "贷", "5.00", "95.00", "622200000000333", "", "转存", "C1234567", "123456783", "")]
    return head, rows, line(6, "借", "15.00", "80.00", "6222000000000000444", "丁丁丁", "", "12345678", "123456784", ""), 23, 9


@pytest.mark.parametrize("table", [_unproved_table, _proved_table])
@pytest.mark.parametrize("end", ["\r\n", ""])
def test_a_new_counterparty_account_in_its_place_is_taken_from_a_cut_row(table, end):
    head, rows, last, width, place = table()

    def read_last(cells):
        return _last(table_import.parse(("\r\n".join(",".join(row) for row in (head, *rows, cells)) + end).encode(), suffix=".csv",
                                        _auto_event_profile=True, _structure_reading=True, _amount_sign=True))
    record, row = read_last(last[:width])
    assert (str(row["amount"]), row["payer_account"], row["payee_account"]) == ("15.00", CARD, last[place - 1])
    assert "移来" not in json.dumps(record["details"], ensure_ascii=False)
    # The account's cell itself missing, all to its right has moved: nothing of the row is booked.
    record, row = read_last([*last[:place - 1], *last[place:width]])
    assert row is None and record["disposition"] == "unresolved"


@pytest.mark.parametrize("tail", ["90415183035502084,,", "13948293509,,", "90415183035502084,,货款"])
def test_a_blank_cell_does_not_show_that_no_number_moved(tail):
    """The last row lost the counterparty's blank cell: the serial number stands in its place, a blank one in that of a
    name every row writes. The payment counts, the number is nobody's."""
    head = "交易时间,本方账号,收付标志,交易金额,余额,对方账号,流水号,对方户名,摘要"
    phone = tail.startswith("139")
    serials = ["13912345678", "13812345678", "13712345678"] if phone else ["90415183035502081", "90415183035502082", "90415183035502083"]
    rows = [f"2024-01-0{day} 10:00:00,6222020200011234567,进,10.00,{1000 + 10 * (day - 1)}.00,{peer},{serial},合成甲,货款"
            for day, (peer, serial) in enumerate(zip(("6217000010001234567", "", "6217000010001234567"), serials), 1)]
    text = "\n".join([head, *rows, f"2024-01-04 10:00:00,6222020200011234567,进,59.00,1079.00,{tail}"]) + "\n"
    plan = table_import.parse(text.encode(), suffix=".csv", _structure_reading=True, _amount_sign=True, _auto_event_profile=True,
                              _retain_physical_csv=True, _ordinary_source_posting=True)
    assert [str(row["amount"]) for row in plan["rows"]] == ["10.00", "10.00", "10.00", "59.00"]
    assert plan["rows"][-1]["payer_account"] == "" and "对方账号" in plan["records"][-1]["details"]["table_structure_basis"]


# A table of one record (table-structure-reading-v20)
ONE_HEAD = ("交易账卡号 交易账号 交易户名 交易证件号码 交易日期 交易金额 交易余额 收付标志 对手账号 对手卡号 现转标志 对手户名 对手身份证号 "
            "对手开户银行 摘要说明 交易币种 交易网点名称 交易场所 交易发生地 交易是否成功 传票号 IP地址 设别编号 对手交易余额 交易流水号 "
            "对手余额 渠道 日志号 凭证种类 凭证号 交易柜员号 备注").split()
ONE = {"交易账卡号": "SYN-CARD-1", "交易账号": "SYN-OWN-1", "交易户名": "合成甲", "交易日期": "20300101 10:11:12", "交易金额": "50",
       "交易余额": "70", "收付标志": "进", "现转标志": "现金", "交易币种": "人民币", "交易网点名称": "合成网点", "交易场所": "柜台",
       "交易发生地": "合成市", "交易是否成功": "是", "传票号": "1234567890123456", "渠道": "柜台", "日志号": "12345678", "交易柜员号": "1234567"}


def _one(**other):
    return [{**ONE, **other}.get(name, "") for name in ONE_HEAD]


@pytest.mark.parametrize("end", ["", "\n"])
def test_the_only_record_of_a_table_counts_without_the_cell_of_its_note(client, make_case, end):
    case = make_case()
    view = preview(client, case, tsv(ONE_HEAD, _one(), cut=1, end=end))
    assert view["table_summary"]["accepted"] == 1 and view["table_summary"]["unresolved"] == 0
    [flow] = booked(client, case, view).values()
    assert (str(flow["amount"]), flow["payee_account"], flow["payer_account"]) == ("50.00", "SYN-OWN-1", "")


@pytest.mark.parametrize("missing", ONE_HEAD[:-1])
def test_the_only_record_of_a_table_waits_where_a_cell_further_left_is_missing(client, make_case, missing):
    row = _one(备注="87654321")
    del row[ONE_HEAD.index(missing)]
    case = make_case()
    view = preview(client, case, tsv(ONE_HEAD, row))
    if (view.get("table_summary") or {}).get("accepted"):  # Only the teller's number may be taken from the note.
        assert missing == "交易柜员号"
        [flow] = booked(client, case, view).values()
        assert (str(flow["amount"]), flow["payee_account"], flow["payer_account"]) == ("50.00", "SYN-OWN-1", "")


@pytest.mark.parametrize("kind", ["转入", "转出", "存入"])
@pytest.mark.parametrize("missing", ["本方账号", "对方账号", "交易金额", "余额", "收付标志", "业务种类"])
def test_a_direction_does_not_show_the_cells_before_it_in_place(client, make_case, missing, kind):
    head = "交易时间 本方账号 对方账号 交易金额 余额 收付标志 业务种类 交易渠道 柜员号 备注".split()
    row = ["2030-01-01 10:11:12", "SYN-OWN-1", "SYN-B-1", "50.00", "70.00", "进", kind, "柜台", "1234567", "12345678"]
    del row[head.index(missing)]
    view = preview(client, make_case(), tsv(head, row))
    assert not (view.get("table_summary") or {}).get("accepted")


@pytest.mark.parametrize("telling,beside,word", [("交易币种", "国家代码", "156"), ("交易币种", "交易国别", "CNY"), ("交易是否成功", "本行交易", "是")])
@pytest.mark.parametrize("missing", ["本方账号", "对方账号", "收付标志", "交易金额", "余额", "telling"])
def test_a_word_two_columns_may_hold_does_not_show_the_cells_before_it_in_place(client, make_case, telling, beside, word, missing):
    head = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "余额", telling, beside, "柜员号", "备注"]
    row = ["2030-01-01 10:11:12", "SYN-OWN-1", "SYN-B-1", "进", "50.00", "70.00", word, word, "1234567", "12345678"]
    del row[head.index(telling if missing == "telling" else missing)]
    case = make_case()
    view = preview(client, case, tsv(head, row))
    if (view.get("table_summary") or {}).get("accepted"):  # Without the telling cell itself nothing that counts has moved.
        assert missing == "telling"
        [flow] = booked(client, case, view).values()
        assert (str(flow["amount"]), flow["payee_account"], flow["payer_account"]) == ("50.00", "SYN-OWN-1", "SYN-B-1")


@pytest.mark.parametrize("status", ["是", "", "交易成功", "-", "无", "0000", "SUCCESS"])
@pytest.mark.parametrize("branch", ["8001", None])
@pytest.mark.parametrize("missing", ["对方账号", "交易金额", "余额", "网点号", "交易是否成功", None])
def test_a_word_repeated_after_a_number_never_takes_the_balance_for_the_amount(client, make_case, status, branch, missing):
    record = {"交易时间": "2030-01-01 10:11:12", "本方账号": "SYN-OWN-1", "对方账号": "SYN-B-1", "收付标志": "进", "交易金额": "50.00",
              "余额": "70.00", "网点号": branch, "交易是否成功": status, "本行交易": "是", "柜员号": "1234567", "备注": "12345678"}
    record = {name: cell for name, cell in record.items() if cell is not None}
    case = make_case()
    view = preview(client, case, tsv(list(record), [cell for name, cell in record.items() if name != (missing or "备注")]))
    counted = (view.get("table_summary") or {}).get("accepted")
    if missing is None:  # Only the note is missing: a word of success beside a number shows it, no other value does.
        assert bool(counted) == (status in {"是", "交易成功"})
    if counted:
        [flow] = booked(client, case, view).values()
        assert (str(flow["amount"]), flow["payee_account"], flow["payer_account"]) == ("50.00", "SYN-OWN-1", "SYN-B-1")
        assert missing not in {"对方账号", "交易金额", "余额"}


@pytest.mark.parametrize("head,change", [
    (ONE_HEAD, {"交易是否成功": "", "交易币种": ""}),   # Nothing shows the number of the last cell in its own column.
    (ONE_HEAD, {"交易流水号": "SYN-7"}),               # A serial after the last telling word may be another column's.
    ([*ONE_HEAD[:-1], "冲正标志"], {}),               # What is missing may tell how to take the record.
    ([*ONE_HEAD[:-1], "对手账户余额"], {})])
def test_the_only_record_of_a_table_waits_where_its_cells_cannot_be_told(client, make_case, head, change):
    view = preview(client, make_case(), tsv(head, _one(**change), cut=1))
    assert not (view.get("table_summary") or {}).get("accepted")
