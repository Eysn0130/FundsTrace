"""Two exports of one own account, one of which leaves a column out, are one book: every row counts once.

Coordinator ruling of 2026-12-24 (09:50): rows alike in time, direction, amount and a moving balance are one posting
where a column is missing on one side; two transaction numbers or two counterparties written differently are not.
"""
import pytest

from app import account_identity, db
from test_cross_source_support import register
from test_posting_prints import counted

OWN, SHOP, OTHER, PEER = "1100000000000000011", "1100000000000000035", "1100000000000000042", "6222000000000000023"
ROWS = [("2026-01-05 10:00:00", "进", "9000.00", "9000.00", SHOP, "商户"), ("2026-01-06 10:00:00", "出", "500.00", "8500.00", PEER, "乙"),
        ("2026-01-07 10:00:00", "出", "70.00", "8430.00", OTHER, "外人"), ("2026-01-08 10:00:00", "进", "33.00", "8463.00", SHOP, "商户"),
        ("2026-01-09 10:00:00", "出", "12.00", "8451.00", OTHER, "外人")]


def _export(name, *, serial=None, names=True, split=False, balance=True, counter=True):
    head = ["交易时间", "本方账号", "本方户名"] + ["对方账号"] * counter + ["对方户名"] * names + (
        ["收入金额", "支出金额"] if split else ["收付标志", "交易金额"]) + ["余额"] * balance + ["币种"] + ["交易流水号"] * bool(serial)
    lines = [",".join(head)]
    for number, (when, side, amount, left, account, holder) in enumerate(ROWS):
        lines.append(",".join([when, OWN, "甲"] + [account] * counter + [holder] * names + (
            [amount if side == "进" else "", amount if side == "出" else ""] if split else [side, amount])
            + [left] * balance + ["CNY"] + [f"{serial}{number:07d}"] * bool(serial)))
    return name, ("\n".join(lines) + "\n").encode()


PLAIN, FULL = {}, {"serial": "SN"}


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("one,other", [
    (PLAIN, PLAIN), (FULL, PLAIN), (PLAIN, FULL), (PLAIN, {"names": False}), ({"names": False}, PLAIN),
    (FULL, {"serial": "SN", "names": False}), ({"names": False}, FULL), (FULL, {"names": False}),
    (FULL, {"names": False, "counter": False}), ({"names": False, "counter": False}, FULL)])
def test_a_column_one_export_leaves_out_makes_no_second_book(client, make_case, one, other, split):
    case = make_case("SYN one book")
    register(client, case, _export("one.csv", **one))
    register(client, case, _export("other.csv", split=split, **other))
    account_identity.wait_idle(30)
    assert counted(client, case) == (5, [("CNY", "9615.00")])
