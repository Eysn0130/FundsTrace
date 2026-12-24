"""2 or 02 in a column that asks 是否成功 and writes 1 or 01 for a success (user ruling of 2026-12-24: a failure on
record is a failure). All values are synthetic and worked by hand."""
import csv
import io

import pytest

from app import table_import
from test_feedback31_reference import COLUMNS, row as bank_row

OWN, PEER = "6200990000000001", "6200990000000002"


def head(asks="交易是否成功", *more):
    return ["交易时间", "本方账号", "对方账号", "收付标志", "交易金额", "账户余额", asks, *more]


def flow(day, flag, amount, balance, code, *more):
    return [f"2026-07-{day:02} 10:00:00", OWN, PEER, flag, amount, balance, code, *more]


def records(rows, columns):
    raw = io.StringIO()
    csv.writer(raw).writerows([columns, *rows])
    return table_import.parse(raw.getvalue().encode(), suffix=".csv", _ordinary_source_posting=True,
                              _amount_sign=True, _structure_reading=True)["records"]


def read(rows, columns):
    """For each row whether it counts ("A"), counts with a question ("q"), failed ("f") or else ("-")."""
    return "".join(("q" if record["details"].get("amount_sign_question") else "A") if record["disposition"] == "accepted"
                   else "f" if record["reason_code"] == "failed_transaction" else "-"
                   for record in records(rows, columns))


@pytest.mark.parametrize("asks", ["交易是否成功", "是否成功", "交易成功标志"])
@pytest.mark.parametrize("yes,no", [("01", "02"), ("1", "02"), ("1", "2")])
def test_a_retried_payment_that_never_went_through_is_not_counted(asks, yes, no):
    rows = [flow(1, "进", "50.00", "50.00", yes), flow(2, "出", "50.00", "0.00", yes),
            *(flow(day, "出", "30.00", "0.00", no) for day in range(3, 9))]
    assert read(rows, head(asks)) == "AA" + "f" * 6
    assert "未成功" in records(rows, head(asks))[-1]["details"]["reason"]


def test_a_row_the_balances_show_moved_counts():
    rows = [flow(1, "进", "50.00", "50.00", "01"), flow(2, "出", "20.00", "30.00", "01"), flow(3, "进", "20.00", "50.00", "02"),
            flow(4, "出", "10.00", "40.00", "01"), flow(5, "出", "10.00", "40.00", "02")]
    assert read(rows, head()) == "AAAAf"


def test_without_a_balance_the_code_alone_withholds_it():
    rows = [flow(1, "进", "50.00", "", "01"), flow(2, "出", "20.00", "", "02")]
    assert read(rows, head()) == "Af"


@pytest.mark.parametrize("codes,reading", [
    (["02", "02"], "qq"),  # No success is written with a code: 02 has no meaning yet.
    (["成功", "02"], "Aq"),
    (["01", "03"], "Aq"), (["01", "09"], "Aq"), (["01", "0"], "Aq"), (["01", ""], "AA"), (["01", "失败"], "Af"),
])
def test_any_other_code_or_basis_reads_as_before(codes, reading):
    got = read([flow(day, "出", "20.00", "", code) for day, code in enumerate(codes, 1)], head())
    assert got.replace("q", "A") == reading.replace("q", "A")
    assert got == reading or codes == ["02", "02"]  # One code on every row is asked about once.


@pytest.mark.parametrize("heading", ["状态码", "返回码", "交易类型", "交易状态", "入账标志", "冲正是否成功"])
def test_the_same_digits_under_another_heading_say_nothing_of_success(heading):
    rows = [flow(1, "出", "20.00", "", "01"), flow(2, "出", "20.00", "", "02")]
    assert "f" not in read(rows, head(heading))


def test_under_whether_it_failed_the_codes_read_the_other_way():
    rows = [flow(1, "出", "20.00", "", "02"), flow(2, "出", "20.00", "", "01")]
    assert read(rows, head("是否失败")) == "Af"


def test_a_success_in_another_column_leaves_the_row_to_the_balances():
    rows = [flow(1, "出", "20.00", "", "01", "成功"), flow(2, "出", "20.00", "", "02", "成功")]
    assert "f" not in read(rows, head("是否成功", "交易状态"))


def test_the_registered_bank_layout_reads_it_so():
    rows = [bank_row(**{"交易是否成功": code, "交易流水号": f"SYN-{day}", "凭证号": f"V-{day}", "交易时间": f"2026-07-0{day} 10:00:00",
                        "交易余额": "0.00"}) for day, code in enumerate(["01", "02", "02", "09"], 1)]
    assert read([[cells.get(name, "") for name in COLUMNS] for cells in rows], COLUMNS).replace("q", "A") == "AffA"
