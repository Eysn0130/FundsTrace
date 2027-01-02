"""A line without a payment closes only on listed wording; any other stays open for the user. Synthetic tables."""
import pytest

from app import table_import, table_structure_reading, table_unseen_headings
from test_automatic_table_import import preview

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,账户余额,币种,交易流水号,摘要\n"
OWN, PARTY = "6222000000000018", "6222000000000101"
ROWS = [f"2026-03-0{day} 08:07:13,{OWN},合成甲,{PARTY},合成乙,出,10.00,{100 - 10 * day}.00,CNY,S2026{day:07d},货款\n" for day in (1, 2, 3)]

LISTED = ["以下空白", "第2页，共3页", "第 2 页", "承前页", "过次页", "制表人：合成丙", "复核：A1023", "打印时间：2026-03-04 10:00:00", "***报表结束***",
          "客服热线：95500-1", "本对账单仅供参考", "Page 2 of 3", "打印机构：合成银行东城支行", "银行盖章", "打印日期2026-12-01，客服热线95588，欢迎垂询", "打印人：李元"]
OPEN = ["漏打一笔，见凭证", "第2页未打印，缺三笔", "打印时间：2026-03-04，缺三笔", "以下空白，另有一笔见附页", "制表人：漏打一笔", "另有两笔未入账",
        "以上金额单位为万元", "以下为美元账户", "上一笔已冲正", "合成银行", "T0012", "打印人：无", "共3笔"]


def table(line, at, padded):
    rows = list(ROWS)
    rows.insert(at, line.replace(",", "，") + ("," * 10 if padded else "") + "\n")
    return (HEAD + "".join(rows)).encode()


CLOSING = ["*** 以上为全部交易 ***", "以上为全部交易", "*** 完 ***", "--- 结束 ---", "==完==", "合成银行股份有限公司", "合成银行东城支行", "明细到此为止",
           "以下无更多记录", "以上为本户全部交易明细", "查询结束", "个人账户明细单", "对账单"]
# No list of words could be complete: whatever does not state the end waits.
WAITING = ["以上交易均已转回", "以上交易均已抹账", "以上交易已回滚", "以上交易均已返还", "以上为测试数据", "更正前数据", "本明细已被替代", "以上交易均为他人账户",
           "以上为对方账户明细", "收支方向相反", "以上均为借方发生额", "以上金额以外汇计", "***英镑***", "以上为积分明细", "现金存入", "工资入账", "***转账***",
           "*** 现金支出 ***", "以上内容由本行提供", "以上全部交易均已转回", "存入合成银行", "对方为合成银行", "明细不完", "打印未完"]


@pytest.mark.parametrize("line", CLOSING)
def test_words_that_can_hold_no_payment_close_by_their_form(line):
    assert table_structure_reading.closing_line([line, "", ""]) and not table_structure_reading.closing_line(["", line])


@pytest.mark.parametrize("line", [*OPEN[:9], *WAITING, "T0012", "共3笔", "*** 漏打一笔 ***", "以上交易均已作废", "以上交易未成功", "***", "合*甲", "货款", "*** 6222 ***",
                                  "以下为其他账户", "余额有误", "以上金额均为美元", "*** ONE PAYMENT MISSING ***"])
def test_words_that_may_speak_of_a_payment_do_not(line):
    assert line == "合成银行" or not table_structure_reading.closing_line([line])


@pytest.mark.parametrize("line", CLOSING[:3])
def test_such_a_line_closes_only_below_the_last_payment(client, make_case, line):
    for at, open_rows in ((3, 0), (1, 1)):
        for padded in (True, False):
            summary = preview(client, make_case(f"合成{at}{padded}"), table(line, at, padded), filename="a.csv")["table_summary"]
            assert (summary["accepted"], summary["unresolved"]) == (3, open_rows), summary["reason_counts"]


@pytest.mark.parametrize("line,note", [("客服电话 95599 000099998", False), ("客服电话：95599 1234567", False), ("客服电话 0000999988887777", False),
                                       ("客服热线 0755 88889999", True), ("客服热线：95500", True)])
def test_a_second_number_beside_a_phone_is_no_note(line, note):
    with table_structure_reading.reading(True):
        assert table_structure_reading.note_line([line]) is note


@pytest.mark.parametrize("line", LISTED)
def test_listed_wording_is_a_note(line):
    with table_structure_reading.reading(True):
        assert table_structure_reading.note_line([line])


@pytest.mark.parametrize("line", OPEN)
def test_any_other_word_in_the_line_keeps_it_open(line):
    with table_structure_reading.reading(True):
        assert not table_structure_reading.note_line([line])


def test_a_label_and_its_value_may_stand_in_cells_of_their_own():
    assert table_structure_reading.note_line(["打印时间", "2026-03-04", "打印人", "合成丙"])
    assert not table_structure_reading.note_line(["打印时间", "2026-03-04", "漏打一笔"])


NO_LEGEND = ["2024-03-05 10:00:00 冲正 500.00", "2024-03-05 10:00:00 冲正", "01：存入500 02：取出300", "1：漏打一笔、2：见凭证", "1：本页缺两笔；2：另附",
             "打印时间：2026-03-01、缺三笔", "打印时间：2024-03-05、柜员：001、退回500", "1：成功；2：另附", "复核：两条另附", "受理机构：余下明细另见附表",
             "经办机构：尚有记录另附", "打印人：见附件"]


@pytest.mark.parametrize("line", NO_LEGEND)
def test_codes_with_any_other_meaning_are_no_legend(line):
    with table_structure_reading.reading(True):
        assert not table_unseen_headings.only_legend([line]) and not table_structure_reading.note_line([line])


@pytest.mark.parametrize("line", ["0：成功；1：失败", "说明：0=交易成功；1=交易失败", "D：借方；C：贷方", "说明：A=交易成功；D=交易未成功，资金未划转", "01=正常 02=冲正"])
def test_listed_meanings_are_a_legend(line):
    assert table_unseen_headings.only_legend([line])


@pytest.mark.parametrize("line,open_rows", [("合计4笔", 1), ("合计3笔", 0), ("2024-03-05 10:00:00 冲正 500.00", 1), ("1：漏打一笔、2：见凭证", 1)])
def test_a_total_of_more_payments_or_a_payment_in_one_cell_stays_open(client, make_case, line, open_rows):
    counts = preview(client, make_case("SYN closing"), table(line, 3, True))["table_summary"]["reason_counts"]
    assert counts["transaction_valid"] == 3 and sum(counts.values()) - 3 - counts.get("footer_note", 0) - counts.get("total_line", 0) == open_rows, counts


@pytest.mark.parametrize("padded", [True, False])
@pytest.mark.parametrize("at", [1, 3])
@pytest.mark.parametrize("line,open_rows", [("第2页，共3页", 0), ("制表人：合成丙", 0), ("漏打一笔，见凭证", 1), ("打印时间：2026-03-04，缺三笔", 1)])
def test_the_line_closes_or_stays_visible_and_the_payments_count(client, make_case, line, open_rows, at, padded):
    summary = preview(client, make_case(), table(line, at, padded), filename="a.csv")["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (3, open_rows), summary["reason_counts"]
    assert summary["reason_counts"].get(table_structure_reading.FOOTER_REASON, 0) == 1 - open_rows


@pytest.mark.parametrize("padded", [True, False])
@pytest.mark.parametrize("line,at,heading,open_rows", [
    ("共3笔", 3, "交易金额", 0), ("以上共 3 笔交易", 3, "交易金额", 0), ("共4笔", 3, "交易金额", 1), ("共2笔", 2, "交易金额", 1), ("共3笔，缺一笔", 3, "交易金额", 1),
    ("单位：元", 3, "交易金额", 0), ("单位：元", 1, "交易金额", 1), ("单位：万元", 3, "交易金额", 1), ("单位：元", 3, "交易金额(万元)", 1),
    ("无此客户", 3, "交易金额", 0), ("未查到符合条件的交易明细。", 3, "交易金额", 0), ("无此客户", 1, "交易金额", 1), ("未查到一笔交易，见附页", 3, "交易金额", 1),
    ("说明：A=柜面；D=网银", 3, "交易金额", 0), ("说明：A=柜面；D=网银，本表缺一笔", 3, "交易金额", 1)])
def test_a_count_a_unit_or_a_legend_closes_the_table_only_where_the_rows_bear_it_out(client, make_case, line, at, heading, open_rows, padded):
    original = table(line, at, padded).replace("交易金额".encode(), heading.encode(), 1)
    summary = preview(client, make_case(), original, filename="a.csv")["table_summary"]
    assert summary["reason_counts"].get(table_structure_reading.FOOTER_REASON, 0) == 1 - open_rows, summary["reason_counts"]
    assert summary["accepted"] + summary["unresolved"] == 3 + open_rows


@pytest.mark.parametrize("text", ["无此客户", "该账户无交易明细", "客户不存在", "查无此户", "系统内未查询到该客户信息", "反馈说明：无相关记录", "该时间段内没有交易记录",
                                  "No such customer", "no details found", "Account does not exist"])
def test_what_a_bank_answers_to_a_query_is_listed(text):
    assert table_structure_reading.query_answer([text])


@pytest.mark.parametrize("text", ["无此笔交易", "有一笔未列明细", "明细不全", "无法打印全部明细", "记录不完整", "未反馈部分交易", "客户经理", "交易明细", "", "无对方账号的交易未列"])
def test_what_says_more_or_something_else_is_no_answer(text):
    assert not table_structure_reading.query_answer([text])


@pytest.mark.parametrize("changed,held", [({}, 0), ({0: "2026-03-99"}, 1), ({0: "2026-03-02 08:07:13"}, 1), ({6: "5.00"}, 1), ({6: ""}, 1),
                                          ({7: "88.00"}, 1), ({3: PARTY}, 1), ({1: OWN}, 1)])
def test_a_zero_without_a_time_or_an_account_is_no_payment(client, make_case, changed, held):
    cells = ["", "", "", "", "", "", "0.00", "", "", "", "无此客户"]
    for at, text in changed.items():
        cells[at] = text
    rows = [*ROWS[:2], ",".join(cells) + "\n", ROWS[2]]
    summary = preview(client, make_case(), (HEAD + "".join(rows)).encode(), filename="a.csv")["table_summary"]
    assert (summary["accepted"], summary["unresolved"]) == (3, held), summary["reason_counts"]
    assert summary["reason_counts"].get("zero_amount", 0) == 1 - held


@pytest.mark.parametrize("cells,told,closes", [("-", "-", True), ("------", "------", True), ("-", "无", True), ("-", "NULL", True), ("查询无结果", "-", True),
                                               ("", "-", False), ("", "无", False),
                                               ("", "账户无交易明细", False)])
def test_an_answer_in_words_or_alone_closes_its_line_by_itself(cells, told, closes):
    """Under 查询反馈结果原因 a dash in a line of dashes is no answer. In words, or alone in its line, it closes the line itself."""
    import io
    first = [cells] if cells == "查询无结果" else [cells] * 11
    line = ",".join([*first, *[""] * (11 - len(first)), told]) + "\n"
    rows = [HEAD.replace("摘要\n", "摘要,查询反馈结果原因\n"), *(row.replace("货款\n", "货款,成功\n") for row in ROWS[:2]), line, ROWS[2].replace("货款\n", "货款,成功\n")]
    plan = table_import.parse(io.BytesIO("".join(rows).encode()), suffix=".csv", _amount_sign=True, _structure_reading=True)
    [record] = [record for record in plan["records"] if record["source_row"] == 4]
    assert len(plan["rows"]) == 3 and record["disposition"] != "unresolved"
    assert (record["reason_code"] == table_structure_reading.FOOTER_REASON) is closes
