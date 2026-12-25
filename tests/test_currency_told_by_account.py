"""A foreign currency written in everyday words, or in a column of the own account, never becomes yuan in silence."""
import json
import time

import pytest

from app import source_ledger, table_import
from test_cross_source_support import register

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
    ("新币", "SGD"), ("新元", "SGD"), ("马币", "MYR"), ("葡币", "MOP"), ("泰币", "THB"), ("卢布", "RUB"), ("美元现钞", "USD"), ("美金户", "USD"), ("港币活期", "HKD")])
def test_a_currency_cell_reads_the_everyday_name(cell, code):
    plan = _plan(",币种", [cell])
    assert _currencies(plan) == [code] * 2 and not _asked(plan)


@pytest.mark.parametrize("cell", ["未知", "XX", "外币", "罗美金", "瑞郎人民币"])
def test_a_currency_cell_that_names_none_stays_open_and_asked(cell):
    plan = _plan(",币种", [cell])
    assert _currencies(plan) == [cell] * 2 and _asked(plan)


@pytest.mark.parametrize("note", ["张三美金账户", "张三美金账户交易明细", "临时美金账户", "李平美金账户", "合成有限公司美金账户", "王不凡美金账户", "主美金账户", "该美金账户", "账户名称：张三美金账户", "合成甲瑞郎账户",
                                  "无锡合成公司美金账户", "合成不动产公司美金账户", "瑞郎", "（港纸）", "币种：瑞郎"])
def test_a_note_of_an_account_in_foreign_money_is_asked_about(note):
    plan = _plan(note=note)
    assert _currencies(plan) == [""] * 2 and _asked(plan)


@pytest.mark.parametrize("note", ["罗美金账户", "王瑞郎账户明细", "欧阳美金账户", "户名：罗美金", "支持加元账户", "平台币账户", "可开通美金账户", "平台币账户交易明细", "户主为王美金账户", "客户王美金账户交易明细", "查询罗美金账户明细", "犯罪嫌疑人王美金账户", "关闭美金账户", "王瑞郎", "本行不办理美金账户业务"])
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
    (",币种,账户性质,账户名称", ["", "美元活期", "张三港币账户"]), (",外币金额,账户性质", ["3.00", "美元活期"]), (",账户币种,账户性质", ["人民币", "美元活期"])])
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


@pytest.mark.parametrize("note", ["币种：港币", "港币账户交易明细", "账号：001123450001 币种：港币", "币种：人民币", "单位：人民币元", "张三人民币账户交易明细"])
@pytest.mark.parametrize("head,cells", [(",账户性质", ["美元活期"]), (",币种,账户名称", ["", "张三美金账户"])])
def test_a_line_above_the_table_in_another_currency_leaves_it_open(note, head, cells):
    plan = _plan(head, cells, note)
    assert _currencies(plan) == ["币种待定"] * 2 and _asked(plan)


def _two_parts(first, second):
    head = HEAD + ",账户性质"
    part = lambda kind, start: [f"2041-01-0{day} 09:01:30,001123450001,合成甲,009123450002,合成乙,收,10.00,{100 + day * 10}.00,{kind}" for day in (start, start + 1)]
    lines = [first, head, *part("活期", 1), second, head, *part("美元活期", 3)]
    return _currencies(table_import.parse(("\n".join(lines) + "\n").encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True))


def test_each_part_of_a_file_is_held_against_the_lines_above_it():
    for line in ("币种：港币", "港币账户交易明细", "币种：人民币"):
        assert _two_parts("合成银行", line)[2:] == ["币种待定"] * 2, line
    assert _two_parts("合成银行", "合成说明") == ["CNY", "CNY", "USD", "USD"]
    assert _two_parts("港币账户", "账号：001123450001 币种：美元") == ["", "", "USD", "USD"]


@pytest.mark.parametrize("head,cells,booked", [
    (",入账金额,账户性质", ["10.00", "美元活期"], "USD"), (",交易币种,入账金额,账户名称", ["HKD", "10.00", "张三美金账户"], "USD"),
    (",币种,入账金额,币种名称", ["", "10.00", "美元"], "USD"), (",入账金额,账户性质", ["10.00", "人民币活期"], "CNY")])
def test_the_booked_amount_is_in_the_account_s_currency(head, cells, booked):
    assert _currencies(_plan(head, cells)) == [booked] * 2


@pytest.mark.parametrize("name,read", [
    ("合成公司-美元", "USD"), ("合成公司 USD", "USD"), ("合成公司(美金)", "USD"), ("美元资本金账户", "USD"), ("合成公司美元外债专户", "USD"), ("美元NRA账户", "USD"),
    ("合成公司（美元）基本户", "USD"), ("美元活期存款(境内)", "USD"), ("李平USD账户", "USD"), ("合成不锈钢公司美元账户", "USD"), ("李为华美元账户", "USD"), ("美元监管账户", "USD"), ("USDNRA", "USD"),
    ("王小美元", "币种待定"), ("李美元账户", "币种待定"), ("合成平台币账户", "CNY"), ("合成美元-餐饮店", "CNY"), ("合成公司USD账户(北京分公司)", "USD"), ("美元账户（合成公司）", "USD"), ("外币户-合成公司", "币种待定"),
    ("港币储蓄户口", "HKD"), ("美元往来户口", "USD"), ("张三美元活期一本通", "USD"), ("美元定期三个月", "USD"), ("美元账户合成支行", "USD"),
    ("合成公司美元待结汇账户", "USD"), ("合成公司（美元）北京分公司", "币种待定"), ("美元资本金账户(合成公司)", "USD"), ("合成公司美元资本金账户(北京分行)", "USD"),
    ("美元贷款户(合成公司)", "USD"), ("美元NRA(合成公司)", "USD"), ("美元-活期-合成公司", "USD"), ("美元大额存单", "币种待定"), ("港元支票户口", "币种待定"),
    ("美元收入待核查", "币种待定"), ("美元户张三", "币种待定"), ("美元户外用品公司", "CNY"), ("韩元庆", "CNY"), ("合成旭日元素餐厅", "CNY"), ("李美元", "CNY"), ("客户王美金账户", "CNY"), ("对方美元账户", "CNY")])
def test_an_account_s_name_is_read_for_its_currency_alone(name, read):
    assert _currencies(_plan(",币种,账户名称", ["", name])) == [read] * 2


@pytest.mark.parametrize("heading", ["账户类型名称", "储种名称", "账户描述", "账户简称", "卡种", "户口类型", "帳戶性質", "帐户性质"])
def test_other_headings_of_the_account_s_kind(heading):
    assert _currencies(_plan("," + heading, ["美元活期"])) == ["USD"] * 2


@pytest.mark.parametrize("cell,read", [("支持美元兑换", "CNY"), ("未开通外币", "CNY"), ("美元双币信用卡", "币种待定"), ("非居民美元活期", "USD"), ("美元活期 无折", "USD"),
                                       ("完美元气卡", "CNY"), ("平台币账户", "CNY")])
def test_an_offer_or_a_card_of_two_currencies_names_no_single_one(cell, read):
    assert _currencies(_plan(",账户说明", [cell])) == [read] * 2


@pytest.mark.parametrize("cells", [["CNY", "人民币", "美元活期"], ["01", "人民币", "美元活期"], ["CNY", "", "美元港币卡"], ["CNY", "", "非居民美元活期"]])
def test_two_columns_in_yuan_do_not_hide_the_contradiction(cells):
    assert not _plan(",币种,币种名称,账户性质", cells)["rows"]


@pytest.mark.parametrize("line,read", [
    ("交易时间,本方账号,本方户名,对方账号,户名,收付标志,交易金额\n2041-01-01 09:01:30,001123450001,合成甲,009123450002,张三美元账户,收,10.00", "CNY"),
    ("交易时间,本方账号,本方户名,对方账号,账户类型,收付标志,交易金额\n2041-01-01 09:01:30,001123450001,合成甲,009123450002,美元活期,收,10.00", "币种待定"),
    ("交易时间,本方账号,本方户名,收付标志,交易金额,对方账号,对方行号,账户名称\n2041-01-01 09:01:30,001123450001,合成甲,收,10.00,009123450002,77,张三美元账户", "CNY"),
    ("交易时间,本方账号,对方账号,户名,收付标志,交易金额\n2041-01-01 09:01:30,001123450001,009123450002,张三美元账户,收,10.00", "币种待定"),
    ("交易时间,本方账号,本方户名,对方账号,付款方式,账户名称,收付标志,交易金额\n2041-01-01 09:01:30,001123450001,合成甲,009123450002,转账,张三美元账户,收,10.00", "USD"),
    ("交易时间,对方账号,对方户名,户名,账号,收付标志,交易金额\n2041-01-01 09:01:30,009123450002,合成乙,张三美元户,001123450001,收,10.00", "USD"),
    ("交易时间,账号,对方账号,对方户名,客户名称,收付标志,交易金额\n2041-01-01 09:01:30,001123450001,009123450002,合成乙,张三美元户,收,10.00", "USD"),
    ("交易时间,付款账号,户名,收款账号,户名,交易金额\n2041-01-01 09:01:30,001123450001,合成甲,009123450002,张三美元户,10.00", "CNY"),
    ("交易时间,付款账号,账户类型,收款账号,账户类型,交易金额\n2041-01-01 09:01:30,001123450001,活期,009123450002,美元活期,10.00", "币种待定")])
def test_a_column_of_the_other_party_never_makes_the_row_foreign(line, read):
    """Behind the counterparty's account its name says nothing of the currency, and whose kind it is stays open."""
    plan = table_import.parse((line + "\n").encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert _currencies(plan) == [read]


@pytest.mark.parametrize("cells,read", [(("美元活期", ""), ["USD", "币种待定"]), (("", "美元活期"), ["币种待定", "USD"])])
def test_a_blank_beside_a_foreign_row_of_the_same_account_is_open(cells, read):
    lines = [HEAD + ",账户性质"] + [f"2041-01-0{day} 09:01:30,001123450001,合成甲,009123450002,合成乙,收,10.00,{100 + day * 10}.00,{cell}"
                                for day, cell in enumerate(cells, 1)]
    plan = table_import.parse(("\n".join(lines) + "\n").encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert _currencies(plan) == read and _asked(plan)


@pytest.mark.parametrize("name", ["韩元庆", "韩元", "合成旭日元素餐厅", "合成日元建材门市部", "王小美元", "李美元账户"])
def test_a_name_that_holds_a_currency_by_chance_never_holds_a_written_yuan(name):
    plan = _plan(",币种,账户名称", ["人民币", name])
    assert _currencies(plan) == ["CNY"] * 2 and not _asked(plan)


def test_a_long_note_is_read_at_once():
    started = time.monotonic()
    _plan(note="合成说明" * 3000)
    assert time.monotonic() - started < 5


def test_an_earlier_reading_is_replayed_as_it_was():
    assert _currencies(_plan(",币种,账户性质", ["", "美元活期"], version=14)) == ["CNY"] * 2
    assert _currencies(_plan(",币种", ["瑞郎"], version=14)) == ["瑞郎"] * 2


@pytest.mark.parametrize("cell,read", [
    ("2024-01-05.05.03:07", "2024-01-05 00:00:00"), ("2024-1-11.05.3:07", "2024-01-11 00:00:00"), ("2024-01-05 09.05:03", "2024-01-05 00:00:00"),
    ("2024-01-05 09.05:03.123", "2024-01-05 00:00:00"), ("20240105 09.05:03", "2024-01-05 00:00:00"), ("2024-01-05 09.05:03 AM", "2024-01-05 00:00:00"),
    ("2024-01-05 09:05:03 a.m.", "2024-01-05 09:05:03"), ("2024-01-05-09:05:03.123", "2024-01-05 09:05:03.123000"), ("2024-01-05 09:05:03.", "2024-01-05 09:05:03"),
    ("2024-01-05 09:05:03 2024.01.06", "None"),
    ("2024-01-05 05:03.07", "2024-01-05 00:00:00"), ("2024-01-05 2024-01-06", "None"),
    ("2024-01-05 09:05:03.123", "2024-01-05 09:05:03.123000"), ("2024-01-05 9:5", "2024-01-05 09:05:00"), ("20240105 090503", "2024-01-05 09:05:03")])
def test_a_clock_of_dots_and_colons_is_not_guessed(cell, read):
    from app import importer
    assert str(importer.parse_time(cell)) == read


def test_a_table_with_a_processing_date_alone_says_why_its_rows_wait():
    text = HEAD.replace("交易时间", "处理日期") + "\n2041-01-01,001123450001,合成甲,009123450002,合成乙,收,10.00,110.00\n"
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert [record["reason_code"] for record in plan["records"]] == ["missing_time"]


@pytest.mark.parametrize("name", ["韩元庆账户", "王小美元", "美元户张三"])
def test_the_heading_of_the_amount_settles_a_doubtful_name(name):
    text = _HEADED.format("人民币") + f"2041-01-01 09:01:30,001123450001,{name},009123450002,合成乙,收,10.00\n"
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert _currencies(plan) == ["CNY"] and not _asked(plan)


def test_the_heading_of_the_amount_against_the_account_s_currency_waits():
    text = _HEADED.format("人民币") + "2041-01-01 09:01:30,001123450001,张三美元账户,009123450002,合成乙,收,10.00\n"
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert not plan["rows"] and "照常计入" not in json.dumps(_details(plan), ensure_ascii=False)


_HEADED = "交易时间,账号,账户名称,对方账号,对方户名,收付标志,交易金额({})\n"


def test_each_account_left_open_is_asked_about():
    head = "交易时间,账号,账户名称,对方账号,对方户名,收付标志,交易金额\n"
    text = head + "".join(f"2041-01-01 09:0{n}:30,00112345000{account},{name},009123450002,合成乙,收,10.00\n" for n, (account, name) in enumerate(
        ((1, "韩元庆账户"), (2, "港元支票户口"), (1, "韩元庆账户"), (2, "港元支票户口"))))
    plan = table_import.parse(text.encode(), suffix=".csv", _ordinary_source_posting=True, _amount_sign=True, _structure_reading=True)
    assert _currencies(plan) == ["币种待定"] * 4
    assert [any("question" in key for key in details) for details in _details(plan)] == [True, True, False, False]


@pytest.mark.parametrize("stated", [False, True])
def test_the_question_of_an_unclear_account_type_stays_whichever_file_came_first(client, make_case, stated):
    """2026-12-25: the print read first is the one kept, and with the other went its question about the currency."""
    rows = [f"2041-01-0{day} 09:01:30,001123450001,合成甲,009123450002,合成乙,收,10.00,{100 + day * 10}.00" for day in (1, 2)]
    files = {"open": "\n".join([HEAD + ",账户性质", *(row + ",美元双币信用卡" for row in rows)]) + "\n",
             "plain": "\n".join([HEAD + (",币种" if stated else ""), *(row + (",CNY" if stated else "") for row in rows)]) + "\n"}
    seen = []
    for order in (("open", "plain"), ("plain", "open")):
        cid = make_case(" ".join(order))
        for name in order:
            register(client, cid, (f"{name}.csv", files[name].encode("utf-8-sig")))
        stats = client.get(f"/api/v1/cases/{cid}/stats").json()
        questions = source_ledger.open_questions(cid)
        seen.append((source_ledger.question_counts(questions), json.dumps(stats, sort_keys=True).count('"undecided_groups": 1'),
                     client.get("/api/stats", params={"case_id": cid}).json()["amount_totals"]))
    assert seen[0] == seen[1] and seen[0][0] == {"CNY": 1} and [total["amount"] for total in seen[0][2]] == ["20.00"]
