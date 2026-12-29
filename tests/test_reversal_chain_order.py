"""A reversal that names an original nobody bears is read from the row before it by the clock, not by the sheet
(2026-12-29). A sheet out of the order of time may print a row above it whose balance is higher by just its amount."""
from itertools import permutations

import pytest

from app import table_import
from test_cross_source_support import register
from test_table_restorations import _csv

HEAD = ["交易账号", "交易时间", "交易金额", "交易余额", "收付标志", "备注"]
OWN = "9000000000000001"
NAMED = "冲正业务，原交易流水" + "7401" * 7
FIRST, PAID = ("2026-03-03 09:00:00", "100.00", "600.00", "进", ""), ("2026-03-03 12:30:00", "100.00", "500.00", "出", "")
AGAIN, BACK = ("2026-03-05 10:00:09", "100.00", "400.00", "出", ""), ("2026-03-05 10:00:10", "100.00", "500.00", "进", NAMED)


def _ways(rows):
    """{row: (how it moved, whether it asks)}"""
    plan = table_import.parse(_csv(HEAD, [[OWN, *row] for row in rows]), suffix=".csv", _amount_sign=True, _structure_reading=True)
    flows = {row["_source_row"]: "出" if row["payer_account"] == OWN else "进" for row in plan["rows"]}
    return {rows[record["source_row"] - 2]: (flows.get(record["record_no"]), bool(record["details"].get("amount_sign_question")))
            for record in plan["records"]}


@pytest.mark.parametrize("rows", permutations([FIRST, PAID, AGAIN, BACK]))
def test_a_reversal_is_read_from_the_row_before_it_in_time(rows):
    assert _ways(rows) == {row: (row[3], False) for row in rows}


def test_a_row_of_the_same_second_or_day_leaves_open_which_came_before():
    """One more row at the time of either leaves the row above unproved as the one before: its word stands."""
    for other in (("2026-03-05 10:00:10", "30.00", "470.00", "出", ""), ("2026-03-04", "30.00", "570.00", "出", "")):
        found = _ways([FIRST, BACK, other, AGAIN])
        assert found[BACK][0] == "进"


@pytest.mark.parametrize("at", ["2026-03-03 09:00:00", "2026-03-05 10:00:10"], ids=["the row above", "the reversal"])
def test_a_payment_at_the_time_of_either_confirms_the_word(at):
    """Nothing stands between the two, but a payment of the same second leaves what the reversal started from."""
    paid = (at, "100.00", "400.00", "出", "")
    assert _ways([FIRST, BACK, paid])[BACK][0] == "进"


def test_a_reversal_without_a_word_is_still_read_from_the_row_before_it():
    before, back = ("2026-03-05 10:00:09", "11.00", "89.00", "出", ""), ("2026-03-05 10:00:10", "10.00", "99.00", "", NAMED)
    assert _ways([("2026-03-05 09:00:00", "1.00", "100.00", "进", ""), before, back])[back][0] == "进"


@pytest.mark.parametrize("shuffled_first", [False, True])
def test_a_second_print_out_of_the_order_of_time_is_a_repeat(client, database, make_case, shuffled_first):
    """The payment and its reversal are a pair, whichever file prints them in which order: neither counts, nothing waits."""
    rows = [FIRST, PAID, AGAIN, (*BACK[:4], "冲正原交易，原流水号为" + "7401" * 7)]
    files = [("a.csv", rows), ("b.csv", [rows[0], rows[3], rows[1], rows[2]])]
    case = int(make_case("SYN 冲正两份"))
    for name, lines in files[::-1] if shuffled_first else files:
        register(client, case, (name, _csv(HEAD, [[OWN, *row] for row in lines])))
    assert client.get(f"/api/v1/cases/{case}/stats").status_code == 200
    counted = database.q_raw("select payer_account=? as out,amount,trade_time from effective_flows where case_id=? order by trade_time", [OWN, case])
    assert [(row["out"], str(row["trade_time"])) for row in counted] == [(False, FIRST[0]), (True, PAID[0])]
    held = database.q_raw("""select distinct reason_code from import_records r join import_source_operations o on o.case_id=r.case_id
        and o.source_id=r.source_id and o.active where r.case_id=? and r.disposition not in ('imported','duplicate')""", [case])
    assert not held, held
