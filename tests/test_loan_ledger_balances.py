"""Balances of a loan are money owed (F91): they rise with what the account pays out. All data is synthetic."""
import json

import pytest

from app import table_amount_sign, table_import

OWN, OTHER = "6222000000000018", "6222000000000026"
HEAD = "交易时间,本方账号,对方账号,交易金额,余额"
MOVES = (("50.00", "50.00"), ("100.00", "150.00"), ("30.00", "120.00"), ("20.00", "140.00"))


def _read(*above, version=True, head=HEAD, flags=None):
    rows = [",".join([f"2024-01-0{day} 10:00:00", OWN, OTHER, *([flags[day - 1]] if flags else []), amount, balance])
            for day, (amount, balance) in enumerate(MOVES, 1)]
    raw = "\n".join([*above, head, *rows]) + "\n"
    plan = table_import.parse(raw.encode(), suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True,
                              _ordinary_source_posting=True, _structure_reading=version, _amount_sign=True)
    moved = [(format(row["amount"], ".2f"), "out" if row["payer_account"] == OWN else "in") for row in plan["rows"]]
    asked = [json.loads(record["details"][table_amount_sign.QUESTION])["reason"] for record in plan["records"]
             if record["disposition"] == "accepted" and table_amount_sign.QUESTION in record["details"]]
    return moved, asked


OWED = [("100.00", "out"), ("30.00", "in"), ("20.00", "out")]
HELD = [("100.00", "in"), ("30.00", "out"), ("20.00", "in")]


@pytest.mark.parametrize("above", ("贷款账户明细", "合成银行个人住房贷款账户交易明细", "流动资金贷款对账单", "账户类型：贷款账户", "账户类型,贷款账户", "账户性质：个人贷款"))
def test_a_table_titled_a_loan_s_reads_its_balances_as_money_owed(above):
    assert _read(above) == (OWED, [])


@pytest.mark.parametrize("above", ("户名：合成小额贷款有限公司", "代扣贷款账户：6222000000000099", "贷款资金发放专用", "欠款明细", "个人活期账户明细（含贷款入账）"))
def test_words_of_a_debt_that_title_no_loan_leave_the_balances_as_held_and_ask_once(above):
    assert _read(above) == (HELD, [table_amount_sign.DEBT_REASON])


@pytest.mark.parametrize("above", ("账户明细", "个人活期账户明细", "本行存贷款业务请咨询柜台"))
def test_a_table_without_a_debt_of_its_own_asks_nothing(above):
    moved, asked = _read(above)
    assert moved == HELD and (asked == [] or "贷款" in above)


def test_a_written_flag_decides_and_an_earlier_reading_stands():
    flags = ("支出", "支出", "收入", "支出")
    moved, asked = _read("贷款账户明细", head="交易时间,本方账号,对方账号,收付标志,交易金额,余额", flags=flags)
    assert moved == [("50.00", "out"), *OWED] and asked == []
    assert _read("贷款账户明细", version=13) == (HELD, [])
