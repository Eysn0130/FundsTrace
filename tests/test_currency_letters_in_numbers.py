"""Letters inside a number state no currency, and the table's own currency column decides over a column nobody knows."""
import io

import pytest

from app import table_import, unit_statement_reading
from test_currency_named_outside_the_columns import ASKED, HEAD, ROWS, YUAN, read

OWN = [*HEAD, "币种"]


def booked(above, value="CNY", head=OWN):
    return read([*([line] for line in above), head, *([*row, *([value] if len(head) > len(HEAD) else [])] for row in ROWS)])[0]


@pytest.mark.parametrize("line", ["客户号KHR20001 对账单", "客户号：KHR20001", "编号USD20001 对账单", "流水号 HKD0042", "凭证编号:EUR20260101", "Ref. JPY20001"])
@pytest.mark.parametrize("head", [HEAD, OWN])
def test_the_number_of_a_customer_or_a_voucher_states_no_currency(line, head):
    assert booked([line], head=head) == YUAN


@pytest.mark.parametrize("line", ["USD20001 对账单"])
def test_a_number_without_such_a_label_yields_to_the_column_alone(line):
    assert booked([line]) == YUAN
    assert booked([line], head=HEAD) == ASKED   # Without a column the line is asked about, as before.


@pytest.mark.parametrize("line", ["美元账户交易明细", "币种：USD", "客户号KHR20001 币种：USD", "客户号KHR20001 美元账户对账单", "USD2024年流水", "账号 6200990000000000001HKD", "账号 HKD6200990000000000001"])
def test_a_currency_the_cover_really_states_still_contradicts_the_column(line):
    found, plan = read([[line], OWN, *([*row, "CNY"] for row in ROWS)])
    assert found == {} and plan["stats"]["reason_counts"]["invalid_currency"] == 8


@pytest.mark.parametrize("heading", ["synthetic field", "列9", ""])
def test_a_column_nobody_knows_holds_no_row_whose_currency_is_written(heading):
    head = [*HEAD, heading, "币种"]
    assert read([head, *([*row, "USD", "CNY"] for row in ROWS)])[0] == YUAN
    assert read([head, *([*row, "USD", "USD"] for row in ROWS)])[0] == {"USD": 8}
    # Where the named column answers nothing, the other one is asked about.
    assert "CNY" not in read([head, *([*row, "USD", ""] for row in ROWS)])[0]
    assert "CNY" not in read([[*HEAD, heading], *([*row, "USD"] for row in ROWS)])[0]


def test_one_cell_beside_the_first_payment_yields_to_the_column():
    lines = [[*row, "CNY"] for row in ROWS]
    assert read([OWN, [*lines[0], "", "HKD"], *lines[1:]])[0] == YUAN
    lines[4][-1] = ""
    assert read([OWN, [*lines[0], "", "HKD"], *lines[1:]])[0].get("CNY", 0) <= 7   # The blank one is not settled by it.


@pytest.mark.parametrize("heading, cell", [("子账户", "港币"), ("产品名称", "美元活期")])
def test_a_column_about_the_account_still_contradicts(heading, cell):
    assert "CNY" not in read([[*HEAD, heading, "币种"], *([*row, cell, "人民币"] for row in ROWS)])[0]


def test_the_number_of_each_row_states_no_currency():
    assert read([[*HEAD, "客户编码"], *([*row, f"USD{20001 + at}"] for at, row in enumerate(ROWS))])[0] == YUAN


def test_an_older_reading_keeps_its_result():
    """A receipt of version 10 is read again as it was."""
    raw = "\n".join(",".join(line) for line in [["客户号KHR20001 对账单"], OWN, *([*row, "CNY"] for row in ROWS)]).encode()

    def counted(version):
        return len(table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _unit_statement=version)["rows"])
    assert (counted(10), counted(unit_statement_reading.VERSION)) == (0, 8)
