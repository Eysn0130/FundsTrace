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


def test_english_headings_and_earlier_readings_stay_as_they_are():
    assert "counter_account" not in fields("Date,Account,Name,Ref,Payee,Type,Amount,Balance,Currency,No,Memo").values()
    with table_structure_reading.reading(38):
        assert table_import._candidates(["duifangzhanghao"], table_import.VOUCHER_REFERENCE_PROFILE) == {}
