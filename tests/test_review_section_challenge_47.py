"""分区、收付方向与冲正证据的独立核对。"""
import io
import zipfile
from decimal import Decimal

from app import table_amount_sign as sign, table_archive, table_import


H = "交易时间,本方账号,对方账号,收付方向,交易金额,余额,币种,摘要,冲正标志"
E = "2031-01-01 09:01:01,622200001111,622200002222,收入,4.56,8.77,人民币,存款,否"
A = "2031-01-01 10:01:01,622200001111,622200002222,收入,1.23,10,人民币,存款,否"
B = "2031-01-02 10:01:01,622200001111,622200003333,支出,2.34,7.66,人民币,转账,否"
L = B.replace("622200003333", "").replace("转账", "期末余额")
U = "单位,万元"


def read(*lines, packed=False):
    data = ("\n".join(lines) + "\n").encode("utf-8-sig")
    if packed:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("账单.csv", data)
        buf.seek(0)
        return table_archive.parse(buf, structure_reading=True, amount_sign=True)
    return table_import.parse(data, suffix=".csv", _structure_reading=True, _amount_sign=True)


def amounts(plan):
    return [(r["currency"], r["amount"]) for r in plan["rows"]]


def test_continuation():
    p = read(U, H, A, H, B)
    assert amounts(p) == [("CNY", Decimal("12300.00")), ("CNY", Decimal("23400.00"))]
    assert [r["source_row"] for r in p["records"] if r["disposition"] == "accepted"] == [3, 5]


def test_replaced_unit_before_title():
    p = read(U, H, A, "单位,元", "其他流水明细", H, B)
    assert p["records"][-1]["source_row"] == 7
    assert amounts(p) == [("CNY", Decimal("12300.00")), ("CNY", Decimal("2.34"))]


def test_balance_cells_in_yuan():
    p = read(U, H, A.replace(",10,", ",100000元,"), B.replace("7.66", "76600元"))
    assert amounts(p) == [("CNY", Decimal("12300.00")), ("CNY", Decimal("23400.00"))]
    assert [r["balance"] for r in p["rows"]] == [Decimal("100000.00"), Decimal("76600.00")]


def test_opposite_delta():
    p = read(H, A, L.replace("7.66", "12.34"))
    assert amounts(p) == [("CNY", Decimal("1.23"))]
    assert p["records"][-1]["reason_code"] == "balance_line_pending"


def test_negative_income():
    p = read(H.replace("收付方向,交易金额", "收入金额,支出金额"),
             E.replace("收入,4.56", "4.56,"), A.replace("收入,1.23", "1.23,"),
             L.replace("支出,2.34", "-2.34,"))
    assert amounts(p) == [("CNY", Decimal(x)) for x in ("4.56", "1.23", "2.34")]
    assert p["rows"][-1]["payer_account"] == "622200001111"
    assert p["rows"][-1]["balance"] == Decimal("7.66")


def test_denial_against_summary():
    p = read(H, A.replace("1.23", "2.34").replace("2222", "3333"), B.replace("转账", "冲正"))
    assert amounts(p) == [("CNY", Decimal("2.34"))] * 2
    assert [r["payer_account"] for r in p["rows"]] == ["622200003333", "622200001111"]
    details = p["records"][-1]["details"]
    assert not details.get(sign.ROLE_FIELD)
    assert "否" in details[sign.SUSPECT_REASON_FIELD]


def test_reversed_original_in_archive():
    last = B.replace("02 10:", "01 11:").replace("7.66", "10")
    p = read(H + ",是否已冲正", E + ",否", A + ",否", last + ",是", packed=True)
    r = p["records"][-1]
    assert (r["member_path"], r["source_row"]) == ("账单.csv", 4)
    assert r["reason_code"] == "failed_transaction"
    assert amounts(p) == [("CNY", Decimal("4.56")), ("CNY", Decimal("1.23"))]


def test_the_written_balance_unit_does_not_propagate_to_payments_or_foreign_ledgers():
    raw = ("\n".join((U, H, A.replace(",10,", ",100000元,"), B.replace("7.66", "76600元"))) + "\n")
    for version, expected in ((37, []), (True, [("CNY", Decimal("12300.00")), ("CNY", Decimal("23400.00"))])):
        p = table_import.parse(raw.encode(), suffix=".csv", _structure_reading=version, _amount_sign=True)
        assert amounts(p) == expected
        if version == 37:
            assert [r["reason_code"] for r in p["records"][-2:]] == ["conflicting_unit"] * 2
    for changed in (raw.replace("人民币", "USD"), raw.replace("元,", "万元,")):
        p = table_import.parse(changed.encode(), suffix=".csv", _structure_reading=True, _amount_sign=True)
        assert amounts(p) == []
        assert all(r["disposition"] == "unresolved" for r in p["records"][-2:])
    p = read(U, H, A.replace(",1.23,", ",1.23元,"), B.replace("7.66", "76600元"))
    assert p["records"][-2]["reason_code"] == "conflicting_unit"
    assert amounts(p) == [("CNY", Decimal("23400.00"))]
