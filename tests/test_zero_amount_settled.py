"""A zero of open status or direction is settled only where the rows on both sides prove nothing moved. Synthetic."""
import pytest

from app import db
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_same_file_twice import book

HEAD = ["交易时间", "本方账号", "币种", "收付标志", "交易金额", "账户余额", "对方账号", "对方户名", "摘要", "交易状态"]
OWN = "6222000099990001"


def row(n, flag="收", amount="10.00", status="成功", time=None, own=OWN, balance=None, currency="CNY"):
    return [time or f"2026-03-{n:02d} 10:00:00", own, currency, flag, amount, balance or f"{1000 + 10 * n}.00",
            "6222000011110001", "合成乙", "合成往来", status]


def table(place=5, **odd):
    """Eight receipts with a zero row after the fifth, its balance the fifth one's."""
    rows = [row(n) for n in range(1, 9)]
    odd = {"amount": "0.00", "balance": f"{1000 + 10 * place}.00", "time": f"2026-03-{place:02d} 12:00:00", **odd}
    rows.insert(place, row(place, **odd))
    return rows


def read(client, make_case, rows, head=HEAD):
    case = make_case()
    view = preview(client, case, book([head, *rows]), filename="合成.xlsx")
    return case, view, view["table_summary"]["reason_counts"]


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("odd", [dict(flag=""), dict(status="合成待定"), dict(flag="", status="合成待定")],
                         ids=["no direction", "unknown status", "both"])
def test_a_zero_between_two_rows_that_close_is_settled(client, make_case, odd, newest_first):
    rows = table(**odd)
    case, view, reasons = read(client, make_case, rows[::-1] if newest_first else rows)
    assert reasons == {"transaction_valid": 8, "zero_amount": 1}, reasons
    assert complete(client, case, view, ready=True, timeout=60)["result"]["ok"] == 8
    [money] = db.q_raw("select count(*) filter (amount<>0) n, sum(amount) a from flows where case_id=?", [case])
    assert (money["n"], money["a"]) == (8, 80)


@pytest.mark.parametrize("odd", [
    dict(balance="1045.00"), dict(balance=" "), dict(own="6222000099990002"), dict(currency="USD"),
    dict(time="2026-03-05 10:00:00"), dict(time="2026-03-06 10:00:00"), dict(time="2026-03-05"), dict(time="2026-03-20 10:00:00")],
    ids=["another balance", "no balance", "another account", "another currency", "time of the row above",
         "time of the row below", "no clock", "out of order"])
def test_an_unknown_status_leaves_a_zero_a_zero(client, make_case, odd):
    """An unrecognised status withholds no row (docs/automatic-import.md); one of zero moves nothing, whatever stands around it."""
    reasons = read(client, make_case, table(**{"flag": "", "status": "合成待定", **odd}))[2]
    # The ruling of 2026-12-29: a balance that moves at the zero row contradicts the zero.
    assert reasons == {"transaction_valid": 8, "missing_amount" if odd.get("balance") == "1045.00" else "zero_amount": 1}


def test_a_zero_of_no_account_waits(client, make_case):
    reasons = read(client, make_case, table(flag="", status="合成待定", own=""))[2]
    assert "zero_amount" not in reasons and reasons["transaction_valid"] == 8


@pytest.mark.parametrize("place", [0, 8])
def test_a_zero_with_one_neighbour_is_a_zero(client, make_case, place):
    reasons = read(client, make_case, table(place, status="合成待定", time="2026-03-01 08:00:00" if not place else "2026-03-08 12:00:00"))[2]
    assert reasons == {"transaction_valid": 8, "zero_amount": 1}


def test_a_zero_printed_twice_is_two_zeros(client, make_case):
    rows = table(status="合成待定")
    assert read(client, make_case, [*rows[:6], rows[5], *rows[6:]])[2] == {"transaction_valid": 8, "zero_amount": 2}


@pytest.mark.parametrize("written", ["12.00", "合成"])
def test_a_zero_beside_another_amount_is_a_zero(client, make_case, written):
    """The column named for the amount says it, whatever an order's amount beside it is."""
    rows = [[*each, written if n == 5 else ""] for n, each in enumerate(table(status="合成待定"))]
    assert read(client, make_case, rows, [*HEAD, "订单金额"])[2] == {"transaction_valid": 8, "zero_amount": 1}


@pytest.mark.parametrize("odd, reason", [(dict(flag=""), "missing_direction"), (dict(status="合成待定"), "unknown_status")])
def test_a_row_with_an_amount_still_waits(client, make_case, odd, reason):
    assert read(client, make_case, table(**{"amount": "77.00", **odd}))[2].get(reason) == 1


@pytest.mark.parametrize("amount, time", [("", None), ("0.00", "2026-13-45")])
def test_a_blank_amount_or_an_unreadable_time_is_no_zero_row(client, make_case, amount, time):
    assert "zero_amount" not in read(client, make_case, table(flag="", amount=amount, **({"time": time} if time else {})))[2]


def test_a_zero_settled_by_the_balances_is_kept_by_a_case_package(client, make_case, tmp_path):
    from app.case_packages import export_package, import_package
    case, view, _reasons = read(client, make_case, table(status="合成待定"))
    assert complete(client, case, view, ready=True, timeout=60)["result"]["ok"] == 8
    restored = import_package(export_package(case)[0])["case_id"]
    count = "select reason_code, count(*) n from import_records where case_id=? group by 1 order by 1"
    assert db.q_raw(count, [restored]) == db.q_raw(count, [case])
