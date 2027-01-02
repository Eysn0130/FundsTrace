"""A dash under a column of clocks says that no clock is written there. The clock of another kind beside it is not taken in
its place: the payment keeps its day, as where a row leaves its only clock out (ruling of 2027-01-02)."""
import pytest

from app import db
from test_ordinary_role_headers import _commit, preview

OWN = [f"1{turn}:20:3{turn}" for turn in range(6)]
SYSTEM = [f"1{turn}:25:0{turn}" for turn in range(6)]
NONE = ["00:00:00"] * 6


def _without(clocks, word):
    return [word if turn == 3 else clock for turn, clock in enumerate(clocks)]


@pytest.mark.parametrize("heading,own,beside,system,read", [
    # Two clocks, neither the known one: the day alone, whether a row leaves one of them out or none.
    ("业务时刻", OWN, "系统时刻", SYSTEM, NONE),
    *(("业务时刻", _without(OWN, word), "系统时刻", SYSTEM, NONE) for word in ("-", "无", "NULL", r"\N")),
    ("业务时刻", ["-"] * 6, "系统时刻", SYSTEM, NONE),
    ("业务时刻", OWN, "系统时刻", _without(SYSTEM, "-"), NONE),
    ("交易时间", ["-"] * 6, "系统时刻", SYSTEM, NONE),
    # A clock of other work that no row writes is like an empty column.
    *((heading, OWN, beside, ["-"] * 6, OWN) for heading, beside in (("业务时刻", "系统时刻"), ("业务时刻", "记账时刻"), ("交易时刻", "系统时刻"))),
    # The only clock of the table stays its clock. The row that leaves it out keeps its day.
    *((heading, _without(OWN, word), "备注", ["货款"] * 6, _without(OWN, "00:00:00"))
      for heading, word in (("业务时刻", ""), ("交易时刻", "-"), *(("业务时刻", word) for word in ("-", "无", "NULL", r"\N")))),
    ("交易时刻", _without(OWN, "-"), "系统时刻", SYSTEM, _without(OWN, "00:00:00")),
    # An empty column writes no clock, so that the table has one.
    ("业务时刻", [""] * 6, "系统时刻", SYSTEM, SYSTEM)])
def test_a_clock_left_out_is_not_taken_from_another_column(client, make_case, heading, own, beside, system, read):
    held, lines = 5000, [f"交易日期,{heading},{beside},本方账号,借贷标志,交易金额,余额,对方账号"]
    for turn, (first, second) in enumerate(zip(own, system)):
        held += 100 + turn
        lines.append(f"2024-03-0{turn + 1},{first},{second},6222000000000000011,贷,{100 + turn}.00,{held}.00,621700000000000{turn:04}")
    case = make_case("SYN clocks left out")
    _commit(client, case, preview(client, case, ("\n".join(lines) + "\n").encode()))
    rows = db.q_raw("select trade_time at_,amount from flows where case_id=? order by amount", [case])
    assert [str(row["at_"]) for row in rows] == [f"2024-03-0{turn + 1} {clock}" for turn, clock in enumerate(read)]
    assert [int(row["amount"]) for row in rows] == [100 + turn for turn in range(6)]
