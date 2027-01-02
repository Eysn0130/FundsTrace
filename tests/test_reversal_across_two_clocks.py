"""One file prints payments with a zone and the written reversal without one, or the other way about (fault 40, ruling of 2027-01-02).

The two clocks are never compared. The page and its balances decide: the reversal stands behind the payment and takes the balance back. Where
they do not decide, both count and the 冲正 asks. Synthetic data only."""
import pytest

from test_cross_source_support import register
from test_mirror_second_review import state

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,借贷标志,交易金额,余额,币种,交易流水号,交易类型,摘要\n"


def row(time, amount, balance, number, kind):
    return f"{time},SYN-B-0002,合成乙,SYN-A-0001,合成甲,贷,{amount},{balance},CNY,{number},{kind},\n"


PAID = row("2041-01-12 09:58:00+00:00", "100.00", 701, "R-SYN1", "转账")


def back(time="2041-01-13", balance=601):
    return row(time, "100.00", balance, "REV-ORPHAN", "转账冲正")


CASES = {
    "a day alone": (PAID + back(), 0, None, 0),
    "a clock": (PAID + back("2041-01-13 08:00:00"), 0, None, 0),
    "up the page": (back() + PAID, 0, None, 0),
    "another receipt between": (PAID + row("2041-01-13", "7.00", 708, "X1", "转账") + back(balance=608), 1, "7.00", 0),
    "the payment without a zone": (row("2041-01-12 17:58:00", "100.00", 701, "R-SYN1", "转账") + back("2041-01-13 01:00:00+00:00"), 0, None, 0),
    "two equal payments": (row("2041-01-12 08:58:00+00:00", "100.00", 601, "R-SYN0", "转账") + PAID + back(), 3, "300.00", 1),
    "the balance rises": (PAID + back(balance=801), 2, "200.00", 1),
    "no balance": (PAID.replace(",701,", ",,") + back(balance=""), 2, "200.00", 1),
    "another party": (PAID + back().replace("SYN-A-0001,合成甲", "6222000000000000789,李测试"), 2, "200.00", 1),
}


@pytest.mark.parametrize("name", CASES)
def test_the_page_and_its_balances_pair_two_clocks(client, make_case, name):
    text, count, total, dots = CASES[name]
    case = make_case(f"SYN {name}")
    register(client, case, ("f.csv", (HEAD + text).encode()))
    assert state(client, case)[:2] == (count, total)
    edges = client.get("/api/graph", params={"case_id": case}).json()["edges"]
    assert sum(edge.get("possible_reversal", {}).get("count", 0) for edge in edges) == dots
