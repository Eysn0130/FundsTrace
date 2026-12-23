"""A zero moves no money whatever its status or direction; every other gap still holds the row. Synthetic."""
import pytest

from app import db
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_same_file_twice import book

HEAD = ["交易时间", "本方账号", "收付标志", "交易金额", "账户余额", "对方账号", "对方户名", "摘要", "交易状态"]


def row(n, flag="收", amount="10.00", status="成功", time=None, own="6222000099990001"):
    return [time or f"2026-03-{n:02d} 10:00:00", own, flag, amount, f"{1000 + n}.00", "6222000011110001", "合成乙", "合成往来", status]


def held(client, make_case, *odd):
    case = make_case()
    view = preview(client, case, book([HEAD, *(row(n) for n in range(1, 9)), *odd]), filename="合成.xlsx")
    return case, view, view["table_summary"]["reason_counts"]


@pytest.mark.parametrize("odd", [dict(flag=""), dict(status="合成待定"), dict(status="", own=""), dict(flag="", status="合成待定")],
                         ids=["no direction", "unknown status", "blank status, no owner", "both"])
def test_a_zero_row_waits_for_nobody(client, make_case, odd):
    case, view, reasons = held(client, make_case, row(9, amount="0.00", **odd))
    assert reasons == {"transaction_valid": 8, "zero_amount": 1}, reasons
    job = complete(client, case, view, ready=True, timeout=60)
    assert job["result"]["ok"] == 8
    [money] = db.q_raw("select count(*) filter (amount<>0) n, sum(amount) a from flows where case_id=?", [case])
    assert (money["n"], money["a"]) == (8, 80)


@pytest.mark.parametrize("odd, reason", [(dict(flag=""), "missing_direction"), (dict(status="合成待定"), "unknown_status")])
def test_a_row_with_an_amount_still_waits(client, make_case, odd, reason):
    assert held(client, make_case, row(9, amount="77.00", **odd))[2].get(reason) == 1


@pytest.mark.parametrize("amount, time", [("", None), ("0.00", "2026-13-45")])
def test_a_blank_amount_or_an_unreadable_time_is_no_zero_row(client, make_case, amount, time):
    assert "zero_amount" not in held(client, make_case, row(9, flag="", amount=amount, time=time))[2]
