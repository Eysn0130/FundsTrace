"""An account kept in a unit nobody knows counts under its own code in a bank's fixed layout as well (fault 29). Synthetic rows only."""
import io
import zipfile

import pytest

from app import db
from test_ordinary_role_headers import _commit, preview

HEAD = ("交易卡号,交易账号,交易时间,交易金额,交易余额,收付标志,交易对手账卡号,现金标志,对手户名,对手身份证号,对手开户银行,摘要说明,交易币种,交易网点名称,交易发生地,交易是否成功,"
        "传票号,IP地址,MAC地址,对手交易余额,交易流水号,日志号,凭证种类,凭证号,交易柜员号,备注,交易类型,查询反馈结果原因")


def _table(unit):
    rows = [("10:00:05", "10.00", "10.00", "进", unit), ("10:01:05", "5.00", "15.00", "进", unit), ("10:02:05", "3.00", "12.00", "出", unit),
            ("11:00:05", "100.00", "100.00", "进", "CNY"), ("11:01:05", "40.00", "60.00", "出", "CNY")]
    return "\n".join([HEAD, *(f"6222000000000000011,1100000000000000011,2024-03-07 {clock},{amount},{left},{way},6222000000000000099,,虚构乙,,,,{code},,,成功,"
                              f",,,,KT{place:06d},,,,,,转账,成功" for place, (clock, amount, left, way, code) in enumerate(rows))]).encode() + b"\n"


@pytest.mark.parametrize("packed", [False, True], ids=["alone", "zip"])
@pytest.mark.parametrize("unit", ["GLD", "XAU", "XYZ"])
def test_a_unit_nobody_knows_counts_under_its_own_code(client, make_case, unit, packed):
    raw = _table(unit)
    if packed:
        held = io.BytesIO()
        with zipfile.ZipFile(held, "w") as archive:
            archive.writestr("虚构甲/明细.csv", raw)
        raw = held.getvalue()
    case = make_case("unit")
    done = _commit(client, case, preview(client, case, raw, **({"filename": "合成.zip"} if packed else {})))
    assert done["stage"] == "done"
    sums = {row["currency"]: (row["n"], f"{row['total']:.2f}") for row in db.q_raw(
        "select currency,count(*) n,sum(amount) total from case_source_effective_flows(?) group by all", [case])}
    assert sums == {unit: (3, "18.00"), "CNY": (2, "140.00")}
