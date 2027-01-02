"""Headings in pinyin, whole or by initials, are read as the Chinese heading they spell, and only where that is sure. Synthetic tables."""
import pytest

from app import table_import, table_structure_reading
from test_automatic_table_import import complete, preview

CHINESE = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,币种,流水号,备注"
WHOLE = "jiaoyishijian,benfangzhanghao,benfanghuming,duifangzhanghao,duifanghuming,shoufubiaozhi,jiaoyijine,zhanghuyue,bizhong,liushuihao,beizhu"
INITIALS = "JYSJ,BFZH,BFHM,DFZH,DFHM,SFBZ,JYJE,YE,BZ,LSH,备注"
OWN = "6222000000000018"
MOVES = [("出", 10, 90), ("进", 25, 115), ("出", 5, 110), ("出", 40, 70), ("进", 12, 82)]
ROWS = [[f"2026-03-0{day} 08:07:1{day}", OWN, "合成甲", f"622200000000010{day % 3}", "合成" + "乙丙丁"[day % 3], way, f"{amount}.00", f"{held}.00", "CNY",
         f"S2026{day:07d}", "货款"] for day, (way, amount, held) in enumerate(MOVES, 1)]


def table(heading, **columns):
    """The rows under a heading line; ``columns``: another text for a whole column, by its place (c3="x")."""
    rows = [[columns.get(f"c{place}", cell) for place, cell in enumerate(row)] for row in ROWS]
    return "\n".join([heading, *map(",".join, rows)]).encode() + b"\n"


def fields(heading, **columns):
    rows = [line.split(",") for line in table(heading, **columns).decode().splitlines()]
    with table_structure_reading.reading(True):
        found = table_import._candidates(rows[0], table_import.VOUCHER_REFERENCE_PROFILE, region_rows=(rows, 1))
    return {rows[0][item["index"]]: field for field, items in found.items() for item in items if "index" in item}


def booked(client, cid, heading):
    view = preview(client, cid, table(heading))
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": len(ROWS)}
    assert complete(client, cid, view)["stage"] == "done"
    kept = ("trade_time", "amount", "currency", "payer_account", "payee_account", "payer_name", "payee_name", "self_account", "direction", "balance", "trade_no", "summary")
    return sorted([str(row.get(name)) for name in kept] for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"])


def test_the_same_payments_are_booked_under_each_spelling(client, make_case):
    wanted = booked(client, make_case("Chinese"), CHINESE)
    assert len(wanted) == len(ROWS)
    assert booked(client, make_case("Whole"), WHOLE) == wanted
    assert booked(client, make_case("Initials"), INITIALS) == wanted


def test_the_other_party_by_initials_beside_chinese_headings():
    heading = CHINESE.replace("对方账号", "DFZH")
    assert fields(heading)["DFZH"] == "counter_account"
    assert fields(CHINESE.replace("对方账号", "DF_ZH").replace("对方户名", "DF_HM"))["DF_HM"] == "counter_name"


@pytest.mark.parametrize("heading,columns,unread", [
    # DF is 贷方 beside 借方, and nothing says the other party where the heading stands alone.
    (CHINESE.replace("对方账号", "DFZH").replace("本方户名", "JFZH"), {}, "DFZH"),
    (CHINESE.replace("对方账号", "DFZH").replace("备注", "贷方行名"), {}, "DFZH"),
    (CHINESE.replace("对方账号", "DFZH").replace("对方户名", "柜员"), {}, "DFZH"),
    # 对方支行, 对方行名, 对方号码.
    (INITIALS, {"c3": "合成银行东城支行"}, "DFZH"), (INITIALS, {"c4": "合成银行东城支行"}, "DFHM"), (INITIALS, {"c4": "62220000"}, "DFHM"),
    # The own account under 贷方账号 or 代付账号.
    (INITIALS, {"c3": OWN}, "DFZH"),
    # 是否标志 and 备注.
    (INITIALS, {"c5": "是"}, "SFBZ"), (INITIALS, {"c8": "货款"}, "BZ"), (INITIALS, {"c8": ""}, "BZ"),
    # 交易数据 and a code that is no figure.
    (INITIALS, {"c0": "A01"}, "JYSJ"), (INITIALS, {"c7": "已"}, "YE"),
    # One code in a Chinese table is not a table written in them.
    (CHINESE.replace("余额", "YE"), {}, "YE"), (CHINESE.replace("币种", "BZ"), {}, "BZ"),
    # Two columns under one code.
    (INITIALS.replace("DFHM", "DFZH"), {}, "DFZH")])
def test_a_code_that_may_mean_something_else_stays_unread(heading, columns, unread):
    assert unread not in fields(heading, **columns)


def test_a_pair_of_lending_codes_is_money_out_and_in():
    read = fields("JYSJ,BFZH,BFHM,DFZH,DFHM,ZT,JFJE,DFJE,BZ,LSH,备注")
    assert (read["JFJE"], read["DFJE"]) == ("expense_amt", "income_amt") and "DFZH" not in read
    assert "DFJE" not in fields(INITIALS.replace("YE", "DFJE"))


CODES = "JYSJ,BFZH,DFZH,DFHM,{},YE,BZ"


def sided(heading, zero):
    """Payments with money in and money out in columns of their own, and their headings as read."""
    rows = [[row[0], OWN, row[3], row[4], *([f"{amount}.00", zero] if way == "进" else [zero, f"{amount}.00"]), row[7], "CNY"]
            for row, (way, amount, held) in zip(ROWS, MOVES)]
    return read_as(heading, rows)


def read_as(heading, rows):
    lines = [heading.split(","), *rows]
    with table_structure_reading.reading(True):
        found = table_import._candidates(lines[0], table_import.VOUCHER_REFERENCE_PROFILE, region_rows=(lines, 1))
    return {lines[0][item["index"]]: field for field, items in found.items() for item in items if "index" in item}


@pytest.mark.parametrize("zero", ["0.00", ""])
def test_money_in_and_out_are_read_together_or_not_at_all(zero):
    read = sided(CODES.format("SRJE,ZCJE"), zero)
    assert (read["SRJE"], read["ZCJE"]) == ("income_amt", "expense_amt")
    for pair in ("ZRJE,ZCJE", "SRJE,FKJE", "zhuanrujine,zhichujine", "shourujine,fukuanjine", "ZRJE,zhichujine"):
        read = sided(CODES.format(pair), zero)
        assert not {"income_amt", "expense_amt"} & set(read.values()), pair
    # A third column of money that is not read may hold payments of its own.
    rows = [[row[0], OWN, row[3], row[4], "0.00", f"{amount}.00", "0.00", "CNY"] for row, (_, amount, _) in zip(ROWS, MOVES)]
    assert not {"income_amt", "expense_amt"} & set(read_as("JYSJ,BFZH,DFZH,DFHM,SRJE,ZCJE,ZRJE,BZ", rows).values())


def dated(heading, *first):
    return read_as(heading, [[*(text.format(day) for text in first), *row[1:]] for day, row in enumerate(ROWS, 1)])


def test_an_end_date_is_no_day_of_a_payment():
    for first in ("2026-12-31", "2026-03-0{}"):
        assert "trade_time" not in dated("KSRQ,JZRQ," + INITIALS[5:], "2026-01-01", first).values()
    assert dated("JYSJ,JZRQ," + INITIALS[5:], "2026-03-0{} 08:07:11", "2026-12-31").get("JZRQ") is None


@pytest.mark.parametrize("clock", ["08:07:1{}", "8:07", "08071{}", "??"])
def test_a_day_is_never_read_without_its_clock(clock):
    assert "JYRQ" in dated("JYRQ,LSBH," + INITIALS[5:], "2026-03-0{}", "A{}")
    read, chinese = dated("JYRQ,JYSJ," + INITIALS[5:], "2026-03-0{}", clock), dated("交易日期,交易时间," + INITIALS[5:], "2026-03-0{}", clock)
    assert ("JYRQ" in read) == ("JYSJ" in read) == (clock != "??")
    if clock != "??":
        assert (read["JYRQ"], read["JYSJ"]) == (chinese["交易日期"], chinese["交易时间"])
    assert "JYRQ" not in dated("JYRQ,JZSJ," + INITIALS[5:], "2026-03-0{}", "08:07:1{}")


def test_the_day_and_its_clock_make_the_time_of_the_payment(client, make_case):
    times = []
    for heading in ("交易日期,交易时间" + CHINESE[4:], "JYRQ,JYSJ" + INITIALS[4:], "jiaoyiriqi,jiaoyishijian" + WHOLE[13:]):
        cid = make_case(heading)
        rows = [[*row[0].split(" "), *row[1:]] for row in ROWS]
        raw = "\n".join([heading, *map(",".join, rows)]).encode() + b"\n"
        assert complete(client, cid, preview(client, cid, raw))["stage"] == "done"
        times.append(sorted(row["trade_time"] for row in client.get(f"/api/v1/cases/{cid}/flows").json()["items"]))
    assert times[0] == times[1] == times[2] == [row[0] for row in ROWS]


def test_a_number_that_is_no_card_is_not_read_under_kh():
    beside = INITIALS.replace("DFZH", "DFKH")
    assert fields(beside, c3="6222000000001007")["DFKH"] == "counter_account"
    for number in ("102100000123", "1000200030", "6222000000001009"):
        assert "DFKH" not in fields(beside, c3=number)
        assert "KH" not in fields(INITIALS.replace("BFZH", "KH"), c1=number)
        assert "BFKH" not in fields(INITIALS.replace("BFZH", "BFKH"), c1=number)
    assert "KH" not in fields(INITIALS.replace("BFZH", "KH"), c1="")
    # 对方支行 with the bank's own number of twelve digits.
    assert "DFZH" not in fields(INITIALS, c3="102100000123")


def test_english_headings_and_earlier_readings_stay_as_they_are():
    assert "counter_account" not in fields("Date,Account,Name,Ref,Payee,Type,Amount,Balance,Currency,No,Memo").values()
    with table_structure_reading.reading(38):
        assert table_import._candidates(["duifangzhanghao"], table_import.VOUCHER_REFERENCE_PROFILE) == {}
