"""F81 (table-structure-reading-v9): the own number stated above a header is read
whole, or not at all. All numbers are synthetic; expected values are written by hand."""
import io
import random
import re
import time

import openpyxl
import pytest

from app import table_import, table_structure_reading
from app.services import upgrade_reread
from test_table_structure_reading import OWN_HEAD, OWN_ROWS, committed, lines, preview
from test_upgrade_reread import revert_current, status
from xls_fixtures import workbook

CARD, OTHER = "6222000000000018", "6222000000000026"
SPACED = "6222 0000 0000 0018"


def stated(*rows, version=True):
    with table_structure_reading.reading(version):
        found = table_structure_reading.own_account(rows, lambda value: str(value).strip())
    if found is None or found["status"] != "one":
        return found and found["status"]
    return found["account"]["value"]


@pytest.mark.parametrize("written,value", [
    (SPACED, SPACED), ("6222\u30000000\u30000000\u30000018", SPACED), ("6222\t0000\t0000\t0018", SPACED),
    ("6222\u00a00000\u00a00000\u00a00018", SPACED), ("6222\n0000\r\n0000\n0018", SPACED),
    ("6222-0000-0000-0018", "6222-0000-0000-0018"), ("6222\u20130000\u20130000\u20130018", "6222-0000-0000-0018"),
    ("0200 0012 0900 1234 567", "0200 0012 0900 1234 567"), ("012-345-678901", "012-345-678901"),
    # A suffix is part of the number, as written.
    (CARD + "-1", CARD + "-1"), (SPACED + "-1", SPACED + "-1"), (SPACED + " - 1", SPACED + "-1"),
    # A currency is not.
    (CARD + "/CNY", CARD), (SPACED + "/CNY", SPACED), (CARD + "(CNY)", CARD), (CARD + "-CNY", CARD),
    (CARD + "CNY", CARD), (CARD + "人民币户", CARD), ("CNY " + CARD, CARD), (CARD + "-1/CNY", CARD + "-1"),
    # Nor is a holder's name, a day, or what another label states.
    (SPACED + " 张三", SPACED), ("张三 " + SPACED, SPACED), ("张三" + CARD, CARD), (CARD + "(张三)", CARD),
    ("ZHANG SAN " + CARD, CARD), (CARD + " 2024-01-01至2024-03-01", CARD), (CARD + " 20240101-20240331", CARD),
    (SPACED + " 证件号码:110101199001010011", SPACED), (CARD + " 对方账号 " + OTHER, CARD),
    (SPACED + "\n户名:张三\n打印时间:2024-01-01 10:00:00", SPACED),
    # Whatever stands right beside its last group.
    (f"{SPACED}(户名：张三)", SPACED), (f"{SPACED}户名：张三", SPACED), (f"{CARD}户名：张三", CARD), (f"{CARD}(户名：张三)", CARD),
    (f"{SPACED}/户名：张三", SPACED), (f"{SPACED}（开户行：合成行）", SPACED), (f"{SPACED}币种:人民币", SPACED),
    (f"{SPACED}对方账号:{OTHER}", SPACED), (f"{SPACED}张三", SPACED), (f"{SPACED}个人账户", SPACED), (f"{SPACED} 户名 张三", SPACED),
    (f"{SPACED} 2024年1月", SPACED), (f"{SPACED} 2024年度", SPACED), (f"{SPACED} 20240101", SPACED), (f"{SPACED} 202401", SPACED),
    (f"{SPACED} 10笔", SPACED), (f"{CARD} 2024-01", CARD), (f"{CARD} 20240101 20240331", CARD), (f"{CARD} 第1页", CARD),
    (f"{CARD} 20240101 - 20240331", CARD), (f"{CARD} 202401-202403", CARD), (f"{CARD} 12月", CARD), (f"{CARD} 1类户", CARD),
    (f"{SPACED}-张三", SPACED), (f"{CARD} 张**", CARD), (f"{CARD} *三", CARD), (f"{CARD} 合成市第2支行", CARD), (CARD + "①", CARD),
    ("①" + CARD, CARD), (CARD + "²", CARD),
    # The days, pages and balances a statement prints beside it.
    *((f"{CARD} {beside}", CARD) for beside in (
        "2024年01月01日-2024年12月31日", "2024年01月01日—2024年12月31日", "2024年1月~2024年12月", "2024年1月-12月", "2024年1-3月",
        "查询期间 2024年01月01日-2024年12月31日", "第 1 页 共 10 页", "第 2 页", "共 10 笔", "共 1234 笔", "余额 1234.56",
        "期初余额 0.00 期末余额 100.00", "上期余额 1,234.56", "人民币 1,234.56", "买买提·艾力", "买买提•艾力", "2024.01-2024.12",
        "2024-01至2024-12", "身份证 110101********0011", "客服 95588", "页码 1", "页码：1/10", "页码:1 / 10", "页数：1-10", "笔数：1,234", "交易笔数：1,234 笔", "1/10页", "第 1/10 页",
        "共 1,234 笔", "合成战略咨询有限公司")),
    # Pages and counts written without their words, or a space before them.
    *((f"{number} {beside}", number) for number in (CARD, SPACED, "0200 0012 0900 1234 567") for beside in (
        "1/1", "1 / 1", "1/12", "Page 1/3", "Page 1 of 3", "1 of 3", "P1/3", "- 1 -", "3 笔", "12 笔", "3 条", "3 页", "1,280 笔",
        "张三 1/1", "人民币 1/1", "1/1 人民币", "2024-01-01 至 2024-12-31 1/3", "1/1 3 笔", "打印日期 2024-01-01 1/1")),
    # Nothing of the number is taken for a page or a count.
    ("6222 0202 0001 1113 333，128笔", "6222 0202 0001 1113 333"), ("6222 0202 0001 1113 333,100页", "6222 0202 0001 1113 333"),
    ("Page " + SPACED, SPACED), ("1/1 page " + SPACED, SPACED), ("page 12-345678901", "12-345678901"),
    (CARD + " - 0001 - 人民币", CARD + "-0001"), ("123456789012 - 01 - 人民币", "123456789012-01"), (CARD + " - 1 - 张三", CARD + "-1"),
    (CARD + " Page 1", CARD), (f"{CARD} 128 笔", CARD), ("0200 0012 0900 1234 567 128 笔", "0200 0012 0900 1234 567"),
    (f"{SPACED} 2024年01月01日-2024年12月31日 第 1 页 共 10 页", SPACED), (f"【{CARD}】", CARD), (f"“{CARD}”", CARD),
    # Letters and hyphens written into the number stay in it; a number that looks like days is one.
    (CARD + "-A1", CARD + "-A1"), (CARD + "-001A", CARD + "-001A"), ("1234-5678-90AB", "1234-5678-90AB"),
    ("6222-0000-0000-001X", "6222-0000-0000-001X"), ("SYN-0001-A", "SYN-0001-A"), ("ABC-DE-12345678", "ABC-DE-12345678"),
    ("NRA" + CARD, "NRA" + CARD), ("2012-10-12-12345678", "2012-10-12-12345678"),
    ("2010-01-05-123456789012", "2010-01-05-123456789012"), ("20001234-20005678", "20001234-20005678"),
    ("SYN-0001", "SYN-0001"), ("SYN-0001 张三", "SYN-0001"), ("'" + CARD, CARD), (f'="{CARD}"', CARD),
])
def test_the_number_is_read_whole(written, value):
    assert stated(["账号：" + written]) == value
    assert stated(["账号：", written]) == value
    assert stated(["户名：张三", "卡号：" + written]) == value


@pytest.mark.parametrize("written", [
    "6222", "6222 0000", "1234567", "SYN 0001", "尾号0018",
    f"{CARD} {OTHER}", f"{CARD}、{OTHER}", f"{CARD}/{OTHER}", f"{CARD}，{OTHER}", f"{CARD}-{OTHER}", f"{CARD} 张三 {OTHER}",
    f"{SPACED} 6222 0000 0000 0026", f"{SPACED}\n6222 0000 0000 0026", "01234 56789\n01234 56780",
    f"{CARD} {OTHER} 1/1", f"{CARD} {OTHER} 3 笔", f"{CARD} 1/1 {OTHER}", f"{CARD} 3 笔 {OTHER}", f"{SPACED} 1/1 6222 0000 0000 0026",
    f"{SPACED} 128 笔", f"{SPACED} 128 笔交易", f"{SPACED} 128 条记录", f"{SPACED} 128  笔流水", f"{SPACED} 1280 笔交易", f"{SPACED} 128 份",
    "6222 0202 0001 1113 333，128 笔", "page 01/123456789012", f"{SPACED} 0018 of 3", f"{CARD}-1 of 3", f"{CARD} 001/002", f"{CARD} 3/1", f"{CARD} 0018/0026", f"{CARD}/1/1",
    CARD + " 1", CARD + "/1", "6222****0018", "6222 **** **** 0018", "6222XXXXXXXX0018", "6.222E+15",
    f"{SPACED} 1", f"{SPACED} 01", f"{SPACED} 2024-01", f"{SPACED} 24-01-01", f"{SPACED} 2024 01 01", f"{SPACED} 100000",
    f"01 {SPACED}", f"001 {SPACED}", f"张三2 {SPACED}", "12345678 20240101",
    CARD + "_1", CARD + "子账户1", CARD + " 序号 2", SPACED + "A", CARD + "A", "Zhang San" + CARD, CARD + "ZHANG SAN", "VISA0018",
    "12345678 12345679", "123456789 123456780", "01234 56789 01234 56780", "123 456 789 123 456 780",
    "12345678901 李四 12345678902", "1234567890和1234567891", f"{CARD} 和 12345678901",
    f"{CARD} 李四 6222  0000  0000  0026", f"{CARD} 李四 6222\t0000\t0000\t0026", f"{CARD} 某培训机构 {OTHER}",
    # Hidden digits, however written.
    "6222 0000 0000 XXXX", "6222 0000 0000 XXX8", "622200000000××××", "622200000000●●●●", "622200000000…", "622200000000...",
    "622200000000####", "622200000000????", "XXXX 0000 0000 0018", "●●●●000000000018", "张三●●●●000000000018",
    "6222 0000 0000 OO18", "6222-0000-0000-XXXX", "622200-XXXXXX-0018", "62220000xx000018",
    "6222 0000 0000 张三 0018", "622200000000(后四位略)", "622200000000 尾号 0018",
    "6222 0000 0000 OOOO", "6222 0000 0000----", "622200000000（已脱敏）", "尾数00000018", "后八位00000018", "20240101120000",
    f"{SPACED[:14]} 0018.00",
    # A letter suffix the groups cannot keep; a name written onto the digits.
    f"{SPACED}-A", f"{SPACED} -A", f"{CARD} -A", "6222-0000-0000-0018ZHANG SAN", "Zhang San6222-0000-0000-0018",
    "12345678ZHANG SAN", f"ZHANG SAN-{CARD}", f"{CARD}-ZHANG SAN",
    # A last group that also reads as a day, a year or a count.
    "12345678 2024", "12345678 001", "12345678 0571", "123456 789012 201201", "6222 0000 0000 2018年结单",
    "6222 0000 0000 0010笔", "0200 0012 0900 1234 567元", f"{SPACED} 100笔", "6222 0000 0000 0018元户名：李四", f"{SPACED} 2024", f"2024 {SPACED}", "1234 5678 9012 1234 5678 9013",
    "张三 13800138000", "张三 110101199001010011", "余额 123456789012", "传真 075588889999",
    "6222.0000.0000.0018", "6222…0018", "OSA6222 0000 0000 0018", "GB29 NWBK 6016 1331 9268 19",
])
def test_a_part_of_a_number_or_one_of_several_is_never_taken(written):
    assert stated(["账号：" + written]) == "pending"
    assert stated(["账号", written]) == "pending"


def test_no_number_states_no_account():
    assert stated(["账号：见附件1"]) is None and stated(["账号：2024-01-01"]) is None
    for days in ("20240101", "20240101-20240331", "202401-202403", "20240101120000"):
        assert stated(["账户：全部 " + days]) is None
    assert stated(["对方账号：" + SPACED]) is None


def test_a_remark_beside_the_whole_number_holds_nothing():
    for remark in ("账户：个人账户(2023版)", "账户：活期 2024年1月", "卡号：尾号0018", "卡号：共12345张", "账户：❶工资❷奖金❸津贴❹其他"):
        assert stated(["账号：" + SPACED, remark]) == SPACED, remark
    for other in ("卡号：尾号0026", "账号：XXXXXXXXXXXX0026 李四", "账号：6223 李四"):
        assert stated(["账号：" + SPACED, other]) == "pending", other


def test_a_number_written_over_two_cells_is_not_taken():
    assert stated(["账号：62220000", "00000018"]) == "pending" and stated(["账号", "6222 0000 0000", "0018"]) == "pending"
    assert stated(["账号：62220000", "●●●●0018"]) == "pending" and stated(["账号：" + SPACED, "001"]) == "pending"
    assert stated(["账号：6222 0000 0000", "2024"]) == "pending"
    for after in ("6222 0000 0000 0026 1/1", "6222-0000-0000-0026 1/1", f"{OTHER} 1/1", f"{OTHER} 3 笔", f"/{OTHER}", f"、{OTHER}"):
        assert stated(["账号：" + CARD, after]) == stated(["账号：", CARD, after]) == "pending", after
    assert stated(["账号：" + CARD], ["账号：20240101120000"]) == "pending"
    for after in ("20240101 120000 1/1", "20240101-120000 3 笔", "20240101120000 1/1", "20241224153000 3 笔", "202412241530 1/1", "20240101120000 第1页", "1/1", "3 笔", "1,280 笔", "第1页 共3页", "20240101", "2024-01-01", "2024-01-01 - 2024-03-31", "2024", "156", SPACED):
        assert stated(["账号：" + CARD, after]) == CARD, after


def test_whatever_is_registered_stands_whole_in_the_source():
    chance = random.Random(81)
    numbers = [CARD, OTHER, SPACED, CARD + "-1", "6222-0000-0000-0018", "1234567890"]
    beside = ["张三", "ZHANG SAN", "户名：李四", "对方账号：" + OTHER, "/CNY", "USD", "（美元）", " 2024-01-01 ", " 20240131 ", " 2024年1月",
              "第1页", "****", "XXXX", "…", " 7 ", "A", "-B", "、", " ", "\n", "\t", "❶", "٣", "#", "：", "尾号0018", "_"]
    for _ in range(4000):
        parts = [chance.choice(numbers), *(chance.choice(beside) for _ in range(chance.randint(0, 4)))]
        chance.shuffle(parts)
        value = stated(["账号：" + chance.choice(("", " ")).join(parts)])
        assert value in (None, "pending", *numbers) or re.search("[A-Z]", value) and value in "".join(parts), parts


def test_a_number_the_read_length_cuts_is_not_taken():
    for lead in range(180, 200):
        assert stated(["账号：" + "字" * lead + CARD]) in ("pending", None, CARD)


def test_a_page_of_text_after_the_label_is_read_at_once():
    began = time.perf_counter()
    for text in ("字" * 32_000, "Ab" * 16_000, "1 " * 16_000, "字1" * 16_000, "-" * 32_000):
        stated(["账号：" + text])
    assert time.perf_counter() - began < 1


def test_an_account_beside_a_card_and_one_number_written_twice():
    with table_structure_reading.reading(True):
        found = table_structure_reading.own_account([[f"卡号：6222 0000 0000 0026 账号：{SPACED}"]], str)
        assert (found["status"], found["account"]["value"], found["card"]["value"]) == ("one", SPACED, "6222 0000 0000 0026")
    assert stated(["账号：" + SPACED], ["账号：" + CARD]) == SPACED
    assert stated(["账号：" + SPACED], ["账号：6222 0000 0000 0026"]) == "pending"


def test_sources_of_earlier_readings_replay_as_they_were_read():
    for version in range(2, 9):
        assert stated(["账号：" + SPACED], version=version) == "6222"
        assert stated(["账号：" + CARD + "/CNY"], version=version) is None


def own_accounts(flows):
    return {row["self_account"] for row in flows}


def test_two_accounts_with_the_same_first_group_stay_two_accounts(client, make_case):
    case = make_case()
    for name, written in (("first.csv", SPACED), ("second.csv", "6222 0000 0000 0026")):
        rows = [[row[0].replace("2024-01", "2024-02" if name == "second.csv" else "2024-01"), *row[1:]] for row in OWN_ROWS]
        view = preview(client, case, lines(["户名：张三", "账号：" + written], OWN_HEAD, *rows), name)
        assert view["table_summary"]["accepted"] == 2
        _job, flows, _stats = committed(client, case, view)
    assert own_accounts(flows) == {SPACED, "6222 0000 0000 0026"}


def test_a_grouped_and_a_plain_writing_are_one_account(client, make_case):
    case = make_case()
    for name, written, month in (("first.csv", SPACED, "2024-01"), ("second.csv", CARD, "2024-02")):
        rows = [[row[0].replace("2024-01", month), *row[1:]] for row in OWN_ROWS]
        view = preview(client, case, lines(["账号：" + written], OWN_HEAD, *rows), name)
        _job, flows, _stats = committed(client, case, view)
    assert len(flows) == 4 and own_accounts(flows) == {CARD}


def test_a_book_under_a_grouped_number_is_one_book_to_its_balances(client, make_case):
    """The flags of a whole book against its balances are judged by its own account, read whole."""
    from test_flags_against_balances import HEADERS, SAVINGS, _book, _flows, _read
    from test_signed_amount_direction import _money_flows

    own = HEADERS.index("本方账号")
    drop = lambda row: [cell for index, cell in enumerate(row) if index != own]
    body = lines(["账号：" + SPACED], drop(HEADERS), *map(drop, _book(SPACED, SAVINGS, wrong=True)))
    case, records = _read(client, make_case, None, body=body)
    assert _money_flows(client, case) == _flows(SPACED, SAVINGS)
    assert {record["details"].get("direction_basis") for record in records.values()
            if record["disposition"] == "imported"} == {"source_flag_reversed_by_balances"}


DASHED = "6222-0000-0000-0018"


@pytest.mark.parametrize("cut", [3, 7, 8])
@pytest.mark.parametrize("first,later", [(SPACED, DASHED), (DASHED, CARD), (SPACED + "/CNY", SPACED), (CARD, DASHED + "（人民币）"),
                                         (CARD + "-RMB", SPACED), (SPACED, DASHED.replace("-", "–")), (CARD, CARD + "人民币户"),
                                         (CARD, "CNY " + CARD), (CARD, CARD + "【CNY】"),
                                         (CARD + "/CNY 户名：张三", CARD + " 户名：张三"), (SPACED, CARD + "（人民币） 张三"),
                                         ("1234-56-789012", "123456789012")])
def test_a_page_that_writes_the_number_otherwise_stays_in_the_book(client, make_case, first, later, cut):
    """A short last page alone cannot show its flags are wrong; the whole book does."""
    from test_flags_against_balances import HEADERS, SAVINGS, _book, _flows, _read
    from test_signed_amount_direction import _money_flows

    own = HEADERS.index("本方账号")
    drop = lambda row: [cell for index, cell in enumerate(row) if index != own]
    number = re.search("[0-9][0-9 –-]+[0-9]", first)[0]
    rows = [drop(row) for row in _book(CARD, SAVINGS, wrong=True)]
    head = ",".join(drop(HEADERS)) + "\n"
    pages = "".join(f"账号：{written}\n{head}" + "".join(",".join(row) + "\n" for row in page)
                    for written, page in ((first, rows[:cut]), (later, rows[cut:])))
    case, _ = _read(client, make_case, None, body=pages.encode())
    [own_number] = own_accounts(client.get(f"/api/v1/cases/{case}/flows?page_size=100").json()["items"])
    assert re.sub("[ –-]", "", own_number) == re.sub("[ –-]", "", number)
    assert _money_flows(client, case) == _flows(own_number, SAVINGS)


def test_titles_join_one_number_and_no_two():
    from app.table_amount_sign import titles

    def one(*texts):
        return len(titles(["账号：" + text for text in texts], whole=True)) == 1
    assert one(SPACED, DASHED, *(DASHED.replace("-", dash) for dash in "‐–−－"), CARD, CARD + "/CNY", SPACED + " RMB",
               DASHED + "(人民币)", CARD + "人民币户", "CNY " + CARD, CARD + "【CNY】", CARD + " 张三", CARD + "/CNY 户名：张三",
               CARD + "（人民币） 开户行：合成支行", CARD + "/CNY 2024-01-01至2024-01-31", CARD + " 第1页 共3页")
    assert one("1234-56-789012", "123456789012") and not one("1234-56-789012", "1234-57-789012")
    for other in (OTHER, CARD + "/USD", CARD + "/USD 户名：张三", CARD + "（美元）", CARD + "（港币）", CARD + "（英镑）", "USD " + CARD, CARD + "人民币定期",
                  CARD + " 活期", CARD + "1", CARD + "-1", CARD + " 客户号：123456"):
        assert not one(CARD, other), other
    assert not one(CARD + "/USD", CARD + "/HKD") and not one(CARD + " 活期", CARD + " 定期")
    assert titles(["户名：张三 账号：" + SPACED], whole=True) == titles(["账号：" + CARD], whole=True)
    assert titles(["贷款明细 账号：" + SPACED], whole=True) != titles(["账号：" + CARD], whole=True)
    # Earlier readings compare titles as written.
    assert len(titles(["账号：" + SPACED, "账号：" + DASHED])) == 2


@pytest.mark.parametrize("cells", ["", "CNY"])
@pytest.mark.parametrize("first,later,written,blank", [
    (CARD, CARD + "/USD", {"CNY": "120.00"}, {"USD": "120.00"}), (CARD, CARD + "（美元）", {"CNY": "120.00"}, {"USD": "120.00"}),
    (CARD + "（人民币）", CARD + "（英镑）", {"CNY": "120.00"}, {"GBP": "120.00"}),
    (SPACED + "/CNY", CARD + "美元户", {"CNY": "120.00"}, {"USD": "120.00"}),
    (CARD, CARD + " 币种：美元", {"CNY": "120.00"}, {"USD": "120.00"}),
    (CARD, SPACED, {"CNY": "240.00"}, {}), (CARD + "/CNY", DASHED + " 币种：人民币", {"CNY": "240.00"}, {}),
    (CARD + "/USD", CARD + "/USD", {}, {"USD": "240.00"})])
def test_a_later_page_in_a_foreign_currency_is_no_page_of_the_yuan_book(client, make_case, first, later, written, blank, cells):
    """One number may hold several currencies: the dollars of a later page are never booked as yuan.

    A blank cell is in the currency the page states; one written CNY contradicts it and is held."""
    at = OWN_HEAD.index("币种")
    page = [[cells if index == at else cell for index, cell in enumerate(row)] for row in OWN_ROWS]
    after = [[row[0].replace("2024-01", "2024-02"), *row[1:]] for row in page]
    body = lines(["账号：" + first], OWN_HEAD, *page, ["账号：" + later], OWN_HEAD, *after)
    assert preview(client, make_case(), body)["table_summary"]["currency_totals"] == (written if cells else {**written, **blank})


def test_a_later_page_in_the_same_foreign_currency_goes_on(client, make_case):
    at = OWN_HEAD.index("币种")
    page = [["USD" if index == at else cell for index, cell in enumerate(row)] for row in OWN_ROWS]
    after = [[row[0].replace("2024-01", "2024-02"), *row[1:]] for row in page]
    body = lines([f"账号：{CARD}/USD"], OWN_HEAD, *page, [f"账号：{SPACED} USD"], OWN_HEAD, *after)
    assert preview(client, make_case(), body)["table_summary"]["currency_totals"] == {"USD": "240.00"}


def test_a_foreign_suffix_never_becomes_a_cny_default(client, make_case):
    at = OWN_HEAD.index("币种")
    head, *rows = [[cell for index, cell in enumerate(row) if index != at] for row in (OWN_HEAD, *OWN_ROWS)]
    plain = [["账号：" + SPACED + "/CNY"], ["账号：" + CARD + "-1", "对方账号：" + OTHER + "/USD"]]
    for above in ([f"账号：{SPACED}/USD"], ["账号", f"{CARD}-USD"], *plain):
        summary = preview(client, make_case(str(above)), lines(above, head, *rows))["table_summary"]
        # Ruling of 2026-12-24: without a currency column the rows count, in no currency.
        assert summary["currency_totals"] == {"CNY" if above in plain else "": "120.00"}, above
    # A CNY column beside it is a contradiction, as 币种：美元 is.
    summary = preview(client, make_case("column"), lines([f"账号：{SPACED}/USD"], OWN_HEAD, *OWN_ROWS))["table_summary"]
    assert summary["currency_totals"] == {}


@pytest.mark.parametrize("beside,foreign", [
    ("{}/usd", True), ("{} 张三 USD", True), ("{}(张三)美元", True), ("{} 现汇美元", True), ("{}，USD", True), ("{}、美元", True),
    ("{}:USD", True), ("{}USD户", True), ("张三美元{}", True), ("张三USD {}", True), ("{}/歐元", True), ("{}/美元現匯", True),
    ("{}US$", True), ("{}$", True), ("{}（美元一般户）", True), ("{}/美元基本户", True), ("{}（美元资本金账户）", True), ("{}/港币往来户", True),
    ("{}（外币一本通）", True), ("{}(多币种)", True), ("{}(本外币一本通)", True), ("{}-USD-1", True), ("{}USD户名：张三", True),
    ("{}/USD开户行:合成行", True), ("{}美元账号名称：张三", True), ("{} 人民币一般户", False),
    ("美元一般户 {}", True), ("美元基本户（{}）", True), ("{}（对公美元一般户）", True), ("{} 某某公司美元一般户", True), ("{} 外汇资本金账户", True),
    ("{} 美金一般户", True), ("{}（工行美元卡）", True), ("{} 双币卡", True), ("{}（对公美元结算）", True), ("{}（现汇户）", True), ("{}（外汇活期）", True), ("{}（日币户）", True), ("{}（美圆户）", True), ("{} 罗美金", False), ("{} 当日币种:人民币", False), ("{} 张美圆", False), ("{} 美圆", True), ("{} 对公美圆", True), ("{}港币", True), ("USD {}", True), ("USD{}", True), ("usd-{}", True), ("{}/CNY", False), ("{} 张福林", False), ("{} 不办理美元业务", False),
    ("{} 人民币户", False), ("{} 户名：美元张", False),
])
def test_a_foreign_currency_written_beside_the_number(beside, foreign):
    for number in (CARD, SPACED, "6222"):
        with table_structure_reading.reading(True):
            assert bool(table_import._own_number_currency_row([["账号：" + beside.format(number)]])) is foreign, number
        with table_structure_reading.reading(8):
            assert not table_import._own_number_currency_row([["账号：" + beside.format(number)]])


def test_a_reprint_grouped_otherwise_is_the_same_account():
    with table_structure_reading.reading(True):
        assert table_structure_reading.same_own_number(SPACED, CARD) and not table_structure_reading.same_own_number(CARD, OTHER)
    with table_structure_reading.reading(8):
        assert not table_structure_reading.same_own_number(SPACED, CARD)


def test_an_account_and_a_card_written_onto_each_other():
    for written in (f"卡号：{OTHER}（账号：{CARD}）", f"卡号：{OTHER}/账号：{CARD}", f"卡号：{OTHER}账号：{CARD}", f"卡号：{OTHER}、账号：{CARD}"):
        assert stated([written]) == CARD, written
    for written in (f"账号：{CARD}、账号：{OTHER}", f"账号：{CARD}/账号：{OTHER}", f"账号：{CARD}账号：{OTHER}",
                    f"账号：{CARD}（人民币）、账号：{OTHER}（美元）", f"账号：{CARD}(人民币)/账号：{OTHER}(美元)",
                    f"账号：{CARD}（张三）、账号：{OTHER}（李四）", f"卡号：{CARD}（主卡）、卡号：{OTHER}（附属卡）",
                    f"账号：{CARD}和账号：{OTHER}", f"账号：{CARD}（人民币）和账号：{OTHER}（美元）",
                    f"账号：{CARD}（中国银行太原分行）、账号：{OTHER}", f"账号：{CARD}（旧）、账号：{OTHER}",
                    f"账号：{CARD}人民币和账号：{OTHER}美元", f"账号：{CARD}、和账号：{OTHER}", f"账号：{CARD}（收款户）、账号：{OTHER}",
                    f"账号：{CARD}（收款户）和账号：{OTHER}", f"账号：{CARD}，和账号：{OTHER}",
                    f"账号：{CARD} 人民币户及账号：{OTHER} 美元户", f"账号：{CARD} 户名：张三以及账号：{OTHER}",
                    f"账号：{CARD} 开户行：中国银行和账号：{OTHER}", f"账号：{CARD}收款户和账号：{OTHER}"):
        assert stated([written]) == "pending", written
    assert stated([f"卡号：{OTHER} 开户行：中国银行太原分行（账号：{CARD}）"]) == CARD
    assert stated([f"卡号：{OTHER} 开户行：中国银行（账号：{CARD}）"]) == CARD
    # Another kind of account is not the owner's.
    for written in (f"卡号：{CARD} 还款账号：{OTHER}", f"账号：{CARD} 收款卡号：{OTHER}", f"账号：{CARD} 原账号：{OTHER}",
                    f"卡号：{CARD} 自动还款开户行及账号：中国银行太原分行 {OTHER}", f"卡号：{CARD} 收款人户名及账号：李四 {OTHER}",
                    f"账号：{CARD} 收款人姓名和卡号：{OTHER}", f"卡号：{CARD} 收款人户名/账号：李四 {OTHER}",
                    f"卡号：{CARD} 收款人户名、账号：{OTHER}", f"卡号：{CARD} 自动还款开户行/账号：太原分行 {OTHER}",
                    f"卡号：{CARD} 收款人：李四（账号：{OTHER}）", f"卡号：{CARD} 约定还款账户：张三（账号：{OTHER}）",
                    f"账号：{CARD} 收款人姓名/卡号：{OTHER}", f"卡号：{CARD} 收款户名：李四（账号：{OTHER}）",
                    f"卡号：{CARD} 收款人： 李四 （账号：{OTHER}）", f"卡号：{CARD} 收款人 李四/账号：{OTHER}",
                    f"卡号：{CARD} 约定还款账户：中国银行 太原分行（账号：{OTHER}）", f"账号：{CARD} 收款人： 李四（卡号：{OTHER}）",
                    f"卡号：{CARD} 收款人（李四）账号：{OTHER}", f"卡号：{CARD} 转入方/账号：{OTHER}"):
        assert stated([written]) == CARD, written
    assert stated([f"对方户名：李四（账号：{OTHER}）"]) is None and stated([f"账号：{CARD}（对方账号：{OTHER}）"]) == CARD


@pytest.mark.parametrize("suffix", [".csv", ".xls", ".xlsx"])
@pytest.mark.parametrize("written,ways", [(f"{CARD} 1/1", 2), (f"{SPACED} 3 笔", 2), (f"{CARD} {OTHER} 1/1", 0)])
def test_a_page_or_a_count_beside_the_number_holds_no_file(client, make_case, suffix, written, ways):
    rows = [["户名：张三", f"账号：{written}"], OWN_HEAD, *OWN_ROWS]
    if suffix == ".csv":
        raw = lines(*rows)
    elif suffix == ".xls":
        raw = workbook([("流水", rows)])
    else:
        book, stream = openpyxl.Workbook(), io.BytesIO()
        for row in rows:
            book.active.append(row)
        book.save(stream)
        raw = stream.getvalue()
    view = preview(client, make_case(), raw, "流水" + suffix)
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (ways, 2 - ways)


@pytest.mark.parametrize("page", ["第 1 页 共 10 页", "页码：1/10", "1/10"])
def test_a_page_heading_repeated_in_the_table_keeps_every_row(client, make_case, page):
    head = [f"账号：{CARD} {page}"], OWN_HEAD
    later = [[row[0].replace("2024-01", "2024-02"), *row[1:]] for row in OWN_ROWS]
    view = preview(client, make_case(), lines(*head, *OWN_ROWS, [head[0][0].replace("第 1", "第 2").replace("1/10", "2/10")], OWN_HEAD, *later))
    assert view["table_summary"]["accepted"] == 4


def test_an_upgrade_rereads_a_cut_account_and_reverts(client, database, make_case, monkeypatch):
    case = make_case()
    with monkeypatch.context() as former:
        former.setattr(table_structure_reading, "whole_own_number", lambda: False)
        view = preview(client, case, lines(["账号：" + SPACED], OWN_HEAD, *OWN_ROWS))
        _job, flows, _stats = committed(client, case, view)
    assert own_accounts(flows) == {"6222"}
    # The source as v8 registered it.
    database.x("update import_sources set readings_json=replace(readings_json,?,?) where case_id=?",
               [table_structure_reading.POLICY, "table-structure-reading-v8", case])
    assert upgrade_reread.run_pending() == {"reread": 1, "skipped": 0}

    def current():
        return own_accounts(client.get(f"/api/v1/cases/{case}/flows?granularity=observations").json()["items"])
    assert current() == {SPACED} and status(client, case)["revert_available"]
    assert revert_current(client, case).status_code == 200
    assert current() == {"6222"}


# F88: an own column blank in every row ------------------------------------

SPLIT_HEAD = ["交易时间", "本方账号", "本方户名", "收入金额", "支出金额", "余额", "对方账号", "对方户名"]


def split_rows(own="", holders=("", "", ""), blank="", day=1):
    return [[f"2024-01-0{day} 10:00:00", own, holders[0], "100.00", blank, "1100.00", "SYN-0002", "李四"],
            [f"2024-01-0{day + 1} 10:00:00", own, holders[1], blank, "30.00", "1070.00", "SYN-0003", "王五"],
            [f"2024-01-0{day + 2} 10:00:00", own, holders[2], "50.00", blank, "1120.00", "SYN-0002", "李四"]]


def parsed(*rows, name="", version=True):
    return table_import.parse(lines(*rows), suffix=".csv", _structure_reading=version, _source_name=name)


@pytest.mark.parametrize("own", ["", "—", "-", "--", "/", "无", "NULL"])
@pytest.mark.parametrize("blank", ["", "—", "0.00"])
def test_an_own_column_blank_in_every_row_takes_the_account_stated_beside_the_table(own, blank):
    rows = split_rows(own, blank=blank)
    for plan in (parsed(["账号：" + CARD], SPLIT_HEAD, *rows), parsed(SPLIT_HEAD, *rows, name=CARD + "流水.csv")):
        assert [(row["self_account"], str(row["amount"])) for row in plan["rows"]] == [
            (CARD, "100.00"), (CARD, "30.00"), (CARD, "50.00")]
        assert [row["payee_account"] == CARD for row in plan["rows"]] == [True, False, True]


def test_a_blank_own_column_takes_no_account_the_source_does_not_settle():
    accepted = lambda *rows, **options: parsed(*rows, **options)["stats"]["ok"]
    rows = split_rows("—")
    assert accepted(SPLIT_HEAD, *rows) == 0
    assert accepted(["账号：" + CARD], ["账号：" + OTHER], SPLIT_HEAD, *rows) == 0
    assert accepted(["账号：6222****0018"], SPLIT_HEAD, *rows) == 0
    # One written number leaves the column to its rows.
    assert accepted(["账号：" + CARD], SPLIT_HEAD, *split_rows(OTHER)[:1], *rows[1:]) == 1
    # Several holders, or another than the one stated, are not one account's rows.
    assert accepted(["账号：" + CARD], SPLIT_HEAD, *split_rows("—", ("张三", "李四", "张三"))) == 0
    assert accepted(["户名：张三"], ["账号：" + CARD], SPLIT_HEAD, *split_rows("—", ("李四",) * 3)) == 0
    assert accepted(["户名：张三"], ["账号：" + CARD], SPLIT_HEAD, *split_rows("—", ("张三",) * 3)) == 3
    # A source read by the version before keeps its rows as they were.
    assert accepted(["账号：" + CARD], SPLIT_HEAD, *rows, version=11) == 0


@pytest.mark.parametrize("days", [("13/07/2024", "14/07/2024", "15/07/2024"), ("07/13/2024", "07/14/2024", "07/15/2024")])
def test_a_number_the_rows_write_is_never_covered_by_the_one_above(days):
    # Whatever way the days are written, the rows' own numbers stand.
    rows = [[day, own, *row[2:]] for day, own, row in zip(days, (OTHER, OTHER, OTHER), split_rows())]
    for plan in (parsed(["账号：" + CARD], SPLIT_HEAD, *rows), parsed(SPLIT_HEAD, *rows, name=CARD + "流水.csv")):
        assert [row["self_account"] for row in plan["rows"]] == [OTHER] * 3
    rows[2][1] = ""
    assert [row["self_account"] for row in parsed(["账号：" + CARD], SPLIT_HEAD, *rows)["rows"]] == [OTHER] * 2


def owners(*table):
    """The own account of each transaction of a table, by its day."""
    return {row["trade_time"].day: row["self_account"] for row in parsed(*table)["rows"]}


def days(own, first, count=3):
    return dict.fromkeys(range(first, first + count), own)


def test_an_account_on_another_line_of_the_table_ends_the_one_stated_above():
    rows, head = split_rows("—"), ["账号：" + CARD]
    # In the own column of a line without a time.
    for line in (["", OTHER, "", "", "", "", "", ""], ["期初余额", OTHER, "", "", "", "1000.00", "", ""]):
        assert parsed(head, SPLIT_HEAD, line, *rows)["stats"]["ok"] == 0
    # Stated halfway down, with no heading of its own: the rows below it are that account's (F89).
    assert owners(head, SPLIT_HEAD, *rows, ["账号：" + OTHER], *split_rows("—", day=5)) == {**days(CARD, 1), **days(OTHER, 5)}
    assert parsed(head, SPLIT_HEAD, *rows, head, *split_rows("—", day=5))["stats"]["ok"] == 6
    # On a later page too, and written with no colon.
    amounts = ["", "", "150.00", "30.00"]
    for line, own in ((["账号：" + OTHER], OTHER), (["账号 " + OTHER], None), (["账　　号：" + OTHER], None),
                      (["户    名：李四 账    号：" + OTHER], None), (["Acct " + OTHER], None), (["账户 6222****0026"], None),
                      ([OTHER], None), (["户名：李四"], None)):
        got = owners(head, SPLIT_HEAD, *rows, SPLIT_HEAD, *split_rows("—", day=4), line, *split_rows("—", day=7))
        assert got == {**days(CARD, 1), **days(CARD, 4), **(days(own, 7) if own else {})}, line
    # Beside an amount it may be the total of the rows above it: neither those nor the ones below are told.
    for line in ([OTHER, *amounts], ["6222****0026", *amounts], ["小计", *amounts, "", "", "", "账号：" + OTHER], ["账号：" + OTHER, *amounts],
                 ["小计", "", "", "150.00", "30.00", OTHER], ["小计", "", "", "账号：" + OTHER, "150.00", "30.00"],
                 ["李四", "", "", "账号：" + OTHER, "150.00", "30.00"], ["", "", "", "6222****0026", "150.00", "30.00"]):
        for heading in ([], [SPLIT_HEAD]):
            assert owners(head, SPLIT_HEAD, *rows, line, *heading, *split_rows("—", day=5)) == {}, line
    for word in ("总计", "累计", "分户小计", "本户合计", "李四"):
        for number, ok in ((OTHER, 0), (CARD, 6)):
            line = [word, *amounts, "", "", "账号：" + number]
            assert parsed(head, SPLIT_HEAD, *rows, line, *split_rows("—", day=5))["stats"]["ok"] == ok, line
    signed = ["交易时间", "本方账号", "收付标志", "交易金额", "余额", "对方账号", "对方户名"]
    flows = [["2024-01-0%d 10:00:00" % day, "", flag, "10.00", "%d.00" % balance, OTHER, "甲"]
             for day, flag, balance in ((1, "收", 110), (2, "支", 100), (3, "收", 110), (4, "支", 100))]
    for text, ok in (("账号：" + OTHER, 0), (OTHER, 0), ("6222****0026", 0), ("支", 4)):
        assert parsed(head, signed, *flows[:2], ["李四", "", text, "20.00"], *flows[2:])["stats"]["ok"] == ok, text
    numbered = lambda table: [[str(index), *row] for index, row in enumerate(table, 1)]
    for text, ok in (("账号：" + OTHER, 0), ("小计 账号：" + OTHER, 0), (OTHER, 0), ("账号：" + CARD, 6), ("合计", 6)):
        plan = parsed(head, ["序号", *SPLIT_HEAD], *numbered(rows), [text, *amounts, ""], *numbered(split_rows("—", day=5)))
        assert plan["stats"]["ok"] == ok, text
    # What speaks of no other account changes nothing.
    for line in (["第 1 页"], ["客服电话：4008888888"], ["账 号 " + SPACED], ["期初余额", "", "", "", "", "1000.00"], ["本月合计", "", "", "150.00", "30.00"]):
        assert parsed(head, SPLIT_HEAD, *rows, line, *split_rows("—", day=5))["stats"]["ok"] == 6, line
    # A remark that names an account says nothing of the table.
    remarked = [[*row, "转入账号：" + OTHER if row is rows[1] else ""] for row in rows]
    assert parsed(head, [*SPLIT_HEAD, "备注"], *remarked)["stats"]["ok"] == 3


def test_a_two_row_header_of_uneven_length_is_read():
    rows = [["2024-01-01 10:00:00", "100.00", "", "1100.00", OTHER, "甲", "货款", CARD],
            ["2024-01-02 10:00:00", "", "30.00", "1070.00", OTHER, "甲", "货款", CARD]]
    plan = parsed(["交易时间", "收入金额", "支出金额", "余额", "对方信息", "", "摘要", "本方账号"],
                  ["", "", "", "", "账号", "户名"], *rows)
    assert [row["self_account"] for row in plan["rows"]] == [CARD] * 2


def test_a_holder_spaced_otherwise_is_one_holder():
    rows = split_rows("—", ("张三", "张 三", "张三"))
    assert parsed(["户名：张三"], ["账号：" + CARD], SPLIT_HEAD, *rows)["stats"]["ok"] == 3


def test_a_blank_own_column_goes_on_over_a_reprinted_header_and_never_to_another_account():
    first, second = split_rows("—"), split_rows("—", day=5)
    head = ["账号：" + CARD]
    assert parsed(head, SPLIT_HEAD, *first, SPLIT_HEAD, *second)["stats"]["ok"] == 6
    assert parsed(head, SPLIT_HEAD, *first, head, SPLIT_HEAD, *second)["stats"]["ok"] == 6
    # The other account's own rows (F89).
    plan = parsed(head, SPLIT_HEAD, *first, ["账号：" + OTHER], SPLIT_HEAD, *second)
    assert [row["self_account"] for row in plan["rows"]] == [CARD] * 3 + [OTHER] * 3


def test_a_blank_own_column_is_booked_under_the_account_above_it(client, make_case):
    case = make_case()
    view = preview(client, case, lines(["户名：张三"], ["账号：" + CARD], SPLIT_HEAD, *split_rows("—")))
    assert (view["table_summary"]["accepted"], view["table_summary"]["unresolved"]) == (3, 0)
    _job, flows, _stats = committed(client, case, view)
    assert own_accounts(flows) == {CARD} and len(flows) == 3
