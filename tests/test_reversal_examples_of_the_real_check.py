"""Invented tables with the faults that the check on real statements found in the one reversal decision (2027-01-02)."""
import pytest

from test_fee_back_with_its_transfer import HEADS, _left

ONE, TWO = "622200000000000045,虚构乙建材有限公司", "622200000000000078,虚构丙贸易有限公司"
ORDER = "跨行转账给虚构乙建材有限公司订单货款"


def _rows(*rows):
    """A text with a code in brackets is the type of its row, any other its remark."""
    lines = [HEADS]
    for at, amount, balance, way, party, text, number in rows:
        remark, kind = ("货款", text) if "（" in text else (text, "转账")
        lines.append(f"100000000011,{at},{amount},{balance},{way},{party},{remark},人民币,成功,{number},{kind}")
    return "\n".join(lines).encode()


def _between(*rows):
    return _rows(("2024-02-24 10:00:00", "200.00", "10000.00", "出", ONE, "货款", "311200000"), *rows,
                 ("2024-03-20 10:00:00", "100.00", "9600.00", "进", TWO, "收款", "311200009"))


@pytest.mark.parametrize("said,clock", (("冲正311200002001跨行转账", "03-07 09:23:45"), ("冲正" + ORDER, "03-07 09:23:45"), ("冲正" + ORDER, "03-07 09:00:01")))
@pytest.mark.parametrize("swapped", (False, True))
def test_the_nearest_of_two_equal_payments_leaves(client, make_case, said, clock, swapped):
    rows = [("2024-03-06 11:20:00", "500.00", "9500.00", "出", ONE, ORDER, "311200001"),
            ("2024-03-07 09:00:00", "500.00", "9000.00", "出", ONE, ORDER, "311200002"),
            (f"2024-{clock}", "500.00", "9500.00", "出", ONE, said, "311200003")]
    if swapped:
        rows[1:] = rows[:0:-1]
    counted, asked = _left(client, make_case, _between(*rows))
    assert [number for number, _ in counted] == ["311200000", "311200001", "311200009"] and not asked


def test_the_name_of_a_kind_of_posting_asks_only_beside_an_equal_payment(client, make_case):
    kind, balance, rows = "账务冲正（ABCDE）/往来转账及补记（FGHIJ）", 10000, [("2024-01-01 09:00:00", "1.00", "10000.00", "进", ONE, "利息", "5000000")]
    for at in range(24):
        way, amount = ("进", 31 + at) if at % 3 else ("出", 71 + at)
        balance += amount if way == "进" else -amount
        rows.append((f"2024-02-{at + 1:02d} 10:00:00", f"{amount}.00", f"{balance}.00", way, ONE, kind, f"60000{at:02d}"))
    counted, asked = _left(client, make_case, _rows(*rows))
    assert len(counted) == 25 and not asked
    # Beside an equal payment one of them asks, and the same words on a few rows speak of those rows.
    rows.append(("2024-03-01 09:00:00", "300.00", f"{balance - 300}.00", "出", TWO, "货款", "7000001"))
    rows.append(("2024-03-01 10:00:00", "300.00", f"{balance}.00", "进", TWO, kind, "7000002"))
    counted, asked = _left(client, make_case, _rows(*rows))
    assert len(counted) == 27 and len(asked) == 1
    few = rows[:4]
    assert len(_left(client, make_case, _rows(*few))[1]) == 3


@pytest.mark.parametrize("before", (False, True))
def test_a_type_name_on_six_rows_asks_only_beside_an_equal_payment(client, make_case, before):
    name, balance, rows = "账务冲正（ABCDE）/往来转账（FGHIJ）", 1000, []
    for at, (way, amount, kind) in enumerate((("进", 300, "转账"), ("出", 120, name), ("进", 450, name), ("出", 80, "转账"), ("出", 210, name), ("进", 999, name),
                                              ("出", 35, "转账"), ("进", 620, name), ("出", 75, name), ("进", 80 if before else 140, name if before else "转账"))):
        balance += amount if way == "进" else -amount
        rows.append(f"100000000011,2024-03-{at + 4:02d} 10:00:00,{amount}.00,{balance}.00,{way},{ONE},货款,人民币,成功,3112000{at:02d},{kind}")
    counted, asked = _left(client, make_case, "\n".join([HEADS, *rows]).encode())
    assert len(counted) == 10 and len(asked) == before


PAID = ("2024-03-07 09:00:00", "500.00", "9500.00", "出", ONE, "货款", "311200001")
BACK = ("2024-03-07 09:23:45", "500.00", "10000.00", "进", ONE, "冲正货款", "311200002")
AFTER = ("2024-03-08 10:00:00", "100.00", "9900.00", "出", TWO, "货款", "311200003")


@pytest.mark.parametrize("field,value", ((5, "冲正"), (5, "货款退回"), (6, "311200099"), (4, TWO)))
@pytest.mark.parametrize("swapped", (False, True))
def test_a_print_of_the_return_in_another_file_leaves_with_the_pair(client, make_case, field, value, swapped):
    print_ = list(BACK)
    print_[field] = value
    files = [[PAID, BACK, AFTER], [tuple(print_), AFTER]]
    counted, _asked = _left(client, make_case, *(_rows(*rows) for rows in (files[::-1] if swapped else files)))
    assert [number for number, _ in counted] == ["311200003"]


@pytest.mark.parametrize("swapped", (False, True))
def test_a_payment_made_again_on_one_day_is_no_print_of_the_first(client, make_case, swapped):
    day = [(row[0][:10], *row[1:]) for row in (PAID, BACK, AFTER)]
    again = ("2024-03-07", "500.00", "9500.00", "出", ONE, "货款", "311200055")
    files = [day, [again]]
    counted, _asked = _left(client, make_case, *(_rows(*rows) for rows in (files[::-1] if swapped else files)))
    assert "311200055" in [number for number, _ in counted]


@pytest.mark.parametrize("text,number", (("冲销货款", "311200001"), ("冲正 原交易流水号：311200001", "311200077")))
@pytest.mark.parametrize("balances", (True, False))
def test_the_number_proves_a_return_of_the_next_day_with_other_rows_between(client, make_case, text, number, balances):
    rows = [PAID, ("2024-03-07 15:00:00", "40.00", "9460.00", "出", TWO, "货款", "311200005"),
            ("2024-03-08 09:00:00", "500.00", "9960.00", "进", ONE, text, number), ("2024-03-09 10:00:00", "100.00", "9860.00", "出", TWO, "货款", "311200009")]
    counted, asked = _left(client, make_case, _rows(*((*row[:2], row[2] if balances else "", *row[3:]) for row in rows)))
    assert [number for number, _ in counted] == ["311200005", "311200009"] and not asked


@pytest.mark.parametrize("fees", ("one", "another"))
@pytest.mark.parametrize("swapped", (False, True))
def test_a_transfer_and_its_fee_leave_together_past_a_nearer_equal_transfer(client, make_case, fees, swapped):
    fee, back = "企业网银跨行转账手续费", [("2024-03-07 15:00:00", "3000.00", "", "进", ONE, "冲正", "311200009"), ("2024-03-07 15:00:00", "10.50", "", "进", "," , "冲正企业网银跨行转账手续费", "311200009")]
    rows = [("2024-03-07 09:00:00", "3000.00", "", "出", ONE, "货款", "311200001"), ("2024-03-07 09:00:00", "10.50", "", "出", ",", fee, "311200001"),
            ("2024-03-07 11:00:00", "3000.00", "", "出", ONE, "货款", "311200002"),
            *([("2024-03-07 11:00:00", "15.00", "", "出", ",", fee, "311200002")] if fees == "another" else []), *(back[::-1] if swapped else back)]
    counted, _asked = _left(client, make_case, _rows(*rows))
    assert {number for number, _ in counted} == {"311200002"}
