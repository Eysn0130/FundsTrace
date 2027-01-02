"""A line without a payment closes only on listed wording; any other stays open for the user. Synthetic tables."""
import pytest

from app import table_structure_reading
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
    ("说明：A=柜面；D=网银", 3, "交易金额", 0), ("说明：A=柜面；D=网银，本表缺一笔", 3, "交易金额", 1)])
def test_a_count_a_unit_or_a_legend_closes_the_table_only_where_the_rows_bear_it_out(client, make_case, line, at, heading, open_rows, padded):
    original = table(line, at, padded).replace("交易金额".encode(), heading.encode(), 1)
    summary = preview(client, make_case(), original, filename="a.csv")["table_summary"]
    assert summary["reason_counts"].get(table_structure_reading.FOOTER_REASON, 0) == 1 - open_rows, summary["reason_counts"]
    assert summary["accepted"] + summary["unresolved"] == 3 + open_rows
