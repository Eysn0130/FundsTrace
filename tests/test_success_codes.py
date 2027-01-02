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


def test_a_bad_row_elsewhere_does_not_hide_what_the_balances_show():
    rows = [flow(1, "进", "100.00", "100.00", "01"), flow(2, "出", "20.00", "80.00", "02"), flow(3, "出", "10.00", "70.00", "01")]
    other = [["2026-07-32 10:00:00", PEER, OWN, "出", "5.00", "60.00", "01"]]
    assert read([*rows, *other], head())[:3].replace("q", "A") == "AAA"
    owed = [name.replace("账户余额", "欠款余额") for name in head()]
    rows = [flow(1, "出", "100.00", "100.00", "01"), flow(2, "出", "20.00", "120.00", "02"), flow(3, "出", "10.00", "130.00", "01")]
    assert read(rows, owed).replace("q", "A") == "AAA"


@pytest.mark.parametrize("yes,no", [("01", "02"), ("成功", "失败")])
def test_a_row_that_did_not_succeed_takes_no_part_in_a_reversal(yes, no):
    columns = head("交易是否成功", "摘要")
    money = flow(1, "进", "200.00", "200.00", yes, "")
    paid = flow(2, "出", "100.00", "100.00", yes, "代扣")
    # The reversal failed: the payment stands.
    assert read([money, paid, flow(3, "进", "100.00", "100.00", no, "冲正"), flow(4, "出", "5.00", "95.00", yes, "")], columns) == "AAfA"
    # A retry failed: the reversal takes back the payment that was made.
    rows = [money, paid, flow(3, "出", "100.00", "100.00", no, "代扣"), flow(4, "进", "100.00", "200.00", yes, "冲正"),
            flow(5, "出", "5.00", "195.00", yes, "")]
    assert read(rows, columns) == "A-f-A"


def test_a_failed_payment_and_its_reversal_leave_nothing_where_a_number_ties_them():
    """With neither a number nor a balance the reversal counts and is marked, as beside a row that says 失败 (2026-12-24)."""
    columns = head("交易是否成功", "摘要", "交易流水号")
    rows = [flow(1, "进", "200.00", "", "01", "", "S1"), flow(2, "出", "100.00", "", "02", "代扣", "S2"),
            flow(3, "进", "100.00", "", "01", "冲正", "S2")]
    assert read(rows, columns) == "A--"
    plain = [cells[:-1] for cells in rows]
    assert read(plain, columns[:-1]) == "AfA"
    assert "原交易未定" in str(records(plain, columns[:-1])[2]["details"])


def test_a_heading_that_lists_its_codes_is_read_by_them():
    rows = [flow(1, "出", "20.00", "", "1"), flow(2, "出", "20.00", "", "2")]
    assert read(rows, head("交易是否成功（1成功 2处理中）")) == "Aq"
    assert read(rows, head("交易是否成功（1成功 2失败）")) == "Af"


def test_a_table_of_nothing_but_such_codes_is_read_by_its_balances():
    # The first has no balance before it: it counts and is asked about. The retries repeat it and moved nothing.
    rows = [flow(day, "出", "30.00", "0.00", "02") for day in range(1, 5)]
    assert read(rows, head()) == "qfff"
    moved = [flow(1, "出", "30.00", "70.00", "02"), flow(2, "出", "30.00", "40.00", "02"), flow(3, "出", "30.00", "40.00", "02")]
    assert read(moved, head()).replace("q", "A") == "AAf"
    assert read([flow(day, "出", "30.00", "", "02") for day in range(1, 5)], head()) == "qqqq"
    bank = [bank_row(**{"交易是否成功": "02", "交易流水号": f"SYN-{day}", "凭证号": f"V-{day}", "交易时间": f"2026-07-0{day} 10:00:00",
                        "交易余额": "0.00"}) for day in range(1, 5)]
    assert read([[cells.get(name, "") for name in COLUMNS] for cells in bank], COLUMNS) == "qfff"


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


@pytest.mark.parametrize("balances", [("500.00", "500.00", "500.00", "495.00"), ("", "", "", "")])
def test_the_bank_layout_read_by_the_strict_pairing_agrees(balances):
    """A minus beside 冲正 is offered to the strict pairing first; the payment it takes back never succeeded."""
    columns = [name for name in tuple(table_import.BANK_FEEDBACK_32_COLUMNS)]
    from test_feedback_cancellations import transaction
    rows = [transaction(**{"交易流水号": number, "交易时间": f"2026-07-0{day} 10:00:00", "收付标志": flag, "交易金额": amount,
                           "交易余额": balance, "交易是否成功": code, "摘要说明": note, "对手交易余额": ""})
            for day, (number, flag, amount, code, note, balance) in enumerate(zip(
                ["SYN-1", "SYN-2", "SYN-2", "SYN-5"], "进出出出", ["500.00", "100.00", "-100.00", "5.00"],
                ["01", "02", "01", "01"], ["", "代扣", "冲正", ""], balances), 1)]
    assert read([[cells.get(name, "") for name in columns] for cells in rows], columns) in {"A--A", "Af-A"}


def test_a_reversal_that_may_take_back_a_successful_payment_is_left_open():
    columns = head("交易是否成功", "摘要")
    third = "6200990000000003"
    rows = [flow(1, "出", "100.00", "", "01", "代发"), flow(1, "出", "100.00", "", "01", "代发"), flow(1, "出", "100.00", "", "02", "代发"),
            flow(1, "进", "100.00", "", "01", "冲正")]
    rows[1][2], rows[3][2] = third, ""
    assert read(rows, columns).replace("q", "A") == "AAfA"


@pytest.mark.parametrize("balances", [("300.00", "200.00", "200.00", "200.00", "195.00"), ("",) * 5])
def test_a_reversal_takes_back_the_failed_payment_not_an_earlier_one(balances):
    columns = head("交易是否成功", "摘要", "交易流水号")
    rows = [flow(1, "进", "300.00", "", "01", "", "S1"), flow(2, "出", "100.00", "", "01", "代扣", "S2"),
            flow(3, "出", "100.00", "", "02", "代扣", "S3"), flow(4, "进", "100.00", "", "01", "冲正", "S3"),
            flow(5, "出", "5.00", "", "01", "", "S5")]
    for cells, balance in zip(rows, balances):
        cells[5] = balance
    assert read(rows, columns) == "AA--A"
    # Without a number the balance tells; without either nothing does, and the reversal is marked.
    plain = [cells[:-1] for cells in rows]
    assert read(plain, columns[:-1]) == ("AA--A" if balances[0] else "AAfAA")
    if not balances[0]:
        assert "原交易未定" in str(records(plain, columns[:-1])[3]["details"])


@pytest.mark.parametrize("layout", ["31", "32", "plain"])
@pytest.mark.parametrize("reverse", [False, True])
def test_retries_beside_a_successful_query_and_balances_all_zero(layout, reverse):
    """查询反馈结果原因 says that the bank answered, not that the payment went through; a balance column that writes 0
    on every row, those that succeeded among them, shows no row to have moved."""
    from test_feedback_cancellations import transaction
    codes = ["01", "02", "02", "01", "02", "02", "02"]
    changes = [{"交易时间": f"2026-07-{day:02} 10:00:00", "交易金额": "30.00", "交易余额": "0", "收付标志": "出", "交易是否成功": code,
                "交易流水号": f"SYN-{day}", "凭证号": f"V-{day}", "交易对手账卡号": "", "对手户名": "", "查询反馈结果原因": "成功"}
               for day, code in enumerate(codes, 1)]
    if layout == "plain":
        columns = [*head(), "查询反馈结果原因"]
        rows = [[*flow(day, "出", "30.00", "0", code), "成功"] for day, code in enumerate(codes, 1)]
        for cells in rows:
            cells[2] = ""
    else:
        columns = COLUMNS if layout == "31" else tuple(table_import.BANK_FEEDBACK_32_COLUMNS)
        make = bank_row if layout == "31" else transaction
        rows = [[make(**cells).get(name, "") for name in columns] for cells in changes]
    expected = "".join("A" if code == "01" else "f" for code in codes)
    assert read(rows[::-1] if reverse else rows, columns).replace("q", "A") == (expected[::-1] if reverse else expected)
