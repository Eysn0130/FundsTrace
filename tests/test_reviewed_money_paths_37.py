"""原行、冲正、余额方向和跨页单位的合成核对。"""
import csv
from decimal import Decimal
import io

from app import table_import


HEAD = ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额"]
OWN = "6200000000000001"
OTHER = "6200000000000002"


def entry(day, way, amount, *cells, party=OTHER):
    return [f"2026-05-{day:02d} 10:00:00", OWN, party, way, amount, *cells]


def read(*lines):
    data = io.StringIO()
    csv.writer(data).writerows(lines)
    plan = table_import.parse(io.BytesIO(data.getvalue().encode()), suffix=".csv",
                              _structure_reading=True, _amount_sign=True, _source_name="合成流水.csv")
    records = {r["source_row"]: r for r in plan["records"]}
    assert len(records) == len(plan["records"])
    positions = {r["record_key"]: n for n, r in records.items()}
    flows = [(positions[r["_record_key"]], r["currency"],
              r["amount"] if r["payee_account"] == OWN else -r["amount"]) for r in plan["rows"]]
    return records, flows


def test_denied_reversal_across_repeated_header():
    # 这份合成表中，标志为否表示本笔不是冲正，备注为客户自由填写。
    head = HEAD + ["账户余额", "冲正标志", "备注"]
    records, flows = read(head, entry(1, "付", "100.00", "900.00", "否", "货款"), head,
                          entry(2, "收", "100.00", "1000.00", "否", "冲正"),
                          entry(3, "付", "50.00", "950.00", "否", "购物"))
    assert records[3]["reason_code"] == "repeated_header"
    assert flows == [(2, "CNY", Decimal("-100.00")), (4, "CNY", Decimal("100.00")),
                     (5, "CNY", Decimal("-50.00"))]
    assert "possible_reversal_reason" in records[4]["details"]
    assert all("reversal_pair_row" not in records[n]["details"] for n in (2, 4))


def test_a_falling_balance_cannot_prove_income():
    records, flows = read(HEAD + ["账户余额", "摘要"],
                          entry(1, "付", "100.00", "1800.00", "货款"),
                          entry(2, "收", "900.00", "900.00", "期末余额", party=""),
                          entry(3, "付", "50.00", "850.00", "货款"))
    assert flows == [(2, "CNY", Decimal("-100.00")), (4, "CNY", Decimal("-50.00"))]
    assert (records[3]["disposition"], records[3]["reason_code"]) == ("unresolved", "balance_line_pending")


def test_continuation_uses_the_current_section_unit():
    head = HEAD + ["币种", "摘要"]
    records, flows = read(["单位", "元", "", "", "", "", ""], head,
                          entry(1, "付", "10.25", "人民币", "货款"),
                          entry(2, "收", "11.00", "人民币", "货款"),
                          ["单位", "万元", "", "", "", "", ""], head,
                          entry(3, "付", "12.34", "人民币", "货款"), head,
                          entry(4, "收", "1.23", "人民币", "货款"))
    assert sorted(records) == [1, 3, 4, 5, 6, 7, 8, 9]
    assert all(records[n]["reason_code"] == "repeated_header" for n in (6, 8))
    assert flows == [(3, "CNY", Decimal("-10.25")), (4, "CNY", Decimal("11.00")),
                     (7, "CNY", Decimal("-123400.00")), (9, "CNY", Decimal("12300.00"))]
