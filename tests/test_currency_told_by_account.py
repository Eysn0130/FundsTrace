"""A foreign currency written in everyday words, or in a column of the own account, never becomes yuan in silence."""
import json

import pytest

from app import table_import

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额"


def _plan(head="", cells=(), note="", version=True):
    rows = [f"2041-01-0{day} 09:01:30,001123450001,合成甲,009123450002,合成乙,收,10.00,{100 + day * 10}.00" + "".join(f",{cell}" for cell in cells)
            for day in (1, 2)]
    text = "\n".join([*([note] if note else ()), HEAD + head, *rows]) + "\n"
    return table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=version)


def _currencies(plan):
    return [row["currency"] for row in plan["rows"]]


def _details(plan):
    return [found if isinstance(found := record["details"], dict) else json.loads(found) for record in plan["records"]]


def _asked(plan):
    return any("question" in key for details in _details(plan) for key in details)


@pytest.mark.parametrize("cell,code", [
    ("瑞郎", "CHF"), ("港纸", "HKD"), ("加币", "CAD"), ("台币", "TWD"), ("日币", "JPY"), ("日圆", "JPY"), ("美钞", "USD"), ("美圆", "USD"), ("欧罗", "EUR"),
    ("新币", "SGD"), ("马币", "MYR"), ("葡币", "MOP"), ("泰币", "THB"), ("卢布", "RUB"), ("美元现钞", "USD"), ("美金户", "USD"), ("港币活期", "HKD")])
def test_a_currency_cell_reads_the_everyday_name(cell, code):
    plan = _plan(",币种", [cell])
    assert _currencies(plan) == [code] * 2 and not _asked(plan)


@pytest.mark.parametrize("cell", ["未知", "XX", "外币", "罗美金", "瑞郎人民币"])
def test_a_currency_cell_that_names_none_stays_open_and_asked(cell):
    plan = _plan(",币种", [cell])
    assert _currencies(plan) == [cell] * 2 and _asked(plan)


@pytest.mark.parametrize("note", ["张三美金账户", "张三美金账户交易明细", "临时美金账户", "主美金账户", "该美金账户", "账户名称：张三美金账户", "合成甲瑞郎账户",
                                  "无锡合成公司美金账户", "合成不动产公司美金账户", "瑞郎", "（港纸）", "币种：瑞郎"])
def test_a_note_of_an_account_in_foreign_money_is_asked_about(note):
    plan = _plan(note=note)
    assert _currencies(plan) == [""] * 2 and _asked(plan)


@pytest.mark.parametrize("note", ["罗美金账户", "王瑞郎账户明细", "欧阳美金账户", "户名：罗美金", "支持加元账户", "平台币账户", "可开通美金账户", "王瑞郎", "本行不办理美金账户业务"])
def test_a_person_or_an_offer_leaves_the_table_in_yuan(note):
    assert _currencies(_plan(note=note)) == ["CNY"] * 2


@pytest.mark.parametrize("heading,cell,code", [
    ("账户性质", "美金账户", "USD"), ("账户类型", "港币活期", "HKD"), ("账户类别", "个人美元结算账户", "USD"), ("存款种类", "瑞郎", "CHF"),
    ("账户名称", "张三美金账户", "USD"), ("户名", "张三(美元户)", "USD"), ("账户名称", "USD活期", "USD"), ("币种名称", "美元", "USD"), ("账户币种", "港纸", "HKD")])
@pytest.mark.parametrize("blank", [True, False])
def test_the_own_account_s_column_names_the_currency(heading, cell, code, blank):
    plan = _plan(f"{',币种' if blank else ''},{heading}", ["", cell] if blank else [cell])
    assert _currencies(plan) == [code] * 2 and not _asked(plan)
    assert heading in _details(plan)[-1]["currency_basis"]


@pytest.mark.parametrize("heading,cell", [
    ("账户名称", "罗美金"), ("账户名称", "罗美金账户"), ("户名", "美元财富科技有限公司"), ("户名", "美元户外用品公司"), ("户名", "香港元朗商行"),
    ("账户性质", "人民币活期"), ("账户类型", "多币种借记卡"), ("账户类型", "活期"),
    # The counterparty's name, a summary and a remark never tell the currency.
    ("对方账户名称", "张三美金账户"), ("对方账户类型", "美元活期"), ("摘要", "美元"), ("备注", "美金账户"), ("附言", "张三美金账户")])
@pytest.mark.parametrize("blank", [True, False])
def test_what_does_not_say_the_account_s_currency_leaves_yuan(heading, cell, blank):
    assert _currencies(_plan(f"{',币种' if blank else ''},{heading}", ["", cell] if blank else [cell])) == ["CNY"] * 2


@pytest.mark.parametrize("head,cells", [
    (",币种,账户类型", ["", "外币活期"]), (",币种,账户类型", ["", "人民币美元双币卡"]), (",账户名称", ["人民币美元双币卡"]),
    (",币种,账户性质,账户名称", ["", "美元活期", "张三港币账户"]), (",外币金额,账户性质", ["3.00", "美元活期"])])
def test_two_currencies_or_an_unnamed_one_stay_open(head, cells):
    plan = _plan(head, cells)
    assert len(plan["rows"]) == 2 and not set(_currencies(plan)) & {"CNY", "USD", "HKD"} and _asked(plan)


@pytest.mark.parametrize("head,cells", [(",币种,账户性质", ["CNY", "美元活期"]), (",币种,账户名称", ["人民币", "张三美金账户"]), (",币种,币种名称", ["CNY", "美元"])])
def test_a_written_yuan_against_the_account_is_held(head, cells):
    plan = _plan(head, cells)
    assert not plan["rows"] and [record["reason_code"] for record in plan["records"]] == ["invalid_currency"] * 2


@pytest.mark.parametrize("head,cells", [(",交易币种,账户性质", ["CNY", "美元活期"]), (",币种,账户币种", ["CNY", "美元"])])
def test_the_currency_of_the_trade_may_differ_from_the_account_s(head, cells):
    assert _currencies(_plan(head, cells)) == ["CNY"] * 2


def test_an_earlier_reading_is_replayed_as_it_was():
    assert _currencies(_plan(",币种,账户性质", ["", "美元活期"], version=14)) == ["CNY"] * 2
    assert _currencies(_plan(",币种", ["瑞郎"], version=14)) == ["瑞郎"] * 2


@pytest.mark.parametrize("cell,read", [
    ("2024-01-05.05.03:07", "2024-01-05 00:00:00"), ("2024-1-11.05.3:07", "2024-01-11 00:00:00"), ("2024-01-05 09.05:03", "2024-01-05 00:00:00"),
    ("2024-01-05 05:03.07", "2024-01-05 00:00:00"), ("2024-01-05 2024-01-06", "None"),
    ("2024-01-05 09:05:03.123", "2024-01-05 09:05:03.123000"), ("2024-01-05 9:5", "2024-01-05 09:05:00"), ("20240105 090503", "2024-01-05 09:05:03")])
def test_a_clock_of_dots_and_colons_is_not_guessed(cell, read):
    from app import importer
    assert str(importer.parse_time(cell)) == read


def test_a_table_with_a_processing_date_alone_says_why_its_rows_wait():
    text = HEAD.replace("交易时间", "处理日期") + "\n2041-01-01,001123450001,合成甲,009123450002,合成乙,收,10.00,110.00\n"
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert [record["reason_code"] for record in plan["records"]] == ["missing_time"]
