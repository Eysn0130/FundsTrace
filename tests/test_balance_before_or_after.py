"""A table without a direction whose balances fit as well when each stands before its payment counts and asks once."""
import io
import json

import pytest

from app import db, table_amount_sign, table_import
from test_import_balance_rule import _booked, _ways

HEAD = "交易时间,交易金额,账号,余额,对方账号"
OWN, OTHER = "6200990000000000001", "6000990000000000011"
DAY = "2024-03-01"
ONE_DAY = [(DAY, "100", "5000"), (DAY, "140", "4900"), (DAY, "175", "4760")]


def table(lines, head=HEAD, more=()):
    return ("\n".join([head, *(",".join((stamp, amount, OWN, balance, OTHER, *more)) for stamp, amount, balance in lines)]) + "\n").encode()


def read(raw):
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    ways = ["" if row["disposition"] != "accepted" else None for row in plan["records"]]
    counted = iter("out" if row["payer_account"] == OWN else "in" for row in plan["rows"])
    asked = [number for number, record in enumerate(plan["records"], 2)
             if (question := record["details"].get("amount_sign_question"))
             and json.loads(question)["reason"].startswith(table_amount_sign.EITHER_WAY_REASON)]
    return [next(counted) if way is None else way for way in ways], asked


@pytest.mark.parametrize("lines, ways", [
    (ONE_DAY, ["in", "in", ""]),
    ([(DAY, "100", "5000"), (DAY, "140", "5140"), (DAY, "175", "5315")], ["", "in", "in"]),
    ([("2024-03-01", "100", "5000"), ("2024-03-02", "100", "4900"), ("2024-03-03", "100", "5000"), ("2024-03-04", "100", "4900")],
     ["", "out", "in", "out"])],
    ids=["one day, falling", "one day, rising", "equal sums on several days"])
def test_balances_that_fit_both_ways_count_and_ask_once(lines, ways):
    found, asked = read(table(lines))
    assert found == ways and len(asked) == 1


@pytest.mark.parametrize("raw", [
    table([("2024-03-01", "100", "5000"), ("2024-03-02", "140", "4860"), ("2024-03-03", "175", "4685"), ("2024-03-04", "20", "4705")]),
    table([(f"{DAY} 09:0{n}:00", amount, balance) for n, (_, amount, balance) in enumerate(((0, "100", "5000"), (0, "140", "4860"), (0, "175", "4685")))]),
    table([(DAY, "-100", "5000"), (DAY, "-140", "4860"), (DAY, "175", "5035")]),
    table(ONE_DAY, head=HEAD + ",收付标志", more=("付",))],
    ids=["days", "clocks", "signs", "a direction column"])
def test_what_tells_the_order_or_the_direction_asks_nothing(raw):
    assert read(raw)[1] == []


def test_the_answer_turns_the_whole_table_and_can_be_taken_back(client, make_case):
    from test_row_direction_answer import settle
    case = _booked(client, make_case("SYN before or after"), table(ONE_DAY))["case_id"]
    before = _ways(case)
    settle(client, db, case, "out", row=2)
    after = _ways(case)
    assert (before, after) == ({2: "in", 3: "in"}, {2: "out", 3: "out"})
    settle(client, db, case, None, row=2)
    assert _ways(case) == before


@pytest.mark.parametrize("title", ["", "其他应付款明细账", "信用卡交易明细", "虚构甲公司与虚构乙公司往来明细账"])
def test_a_ledger_that_may_be_a_debt_and_writes_no_direction_asks_once(title):
    """The row no balance reaches waits for its own direction; the rows that count put one question between them."""
    raw = (title and title + "\n").encode() + table(ONE_DAY)
    plan = table_import.parse(io.BytesIO(raw), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    counted = [record["details"] for record in plan["records"] if record["disposition"] == "accepted"]
    asked = [details for details in counted if details.get("amount_sign_question")]
    hangs_on = [details.get("direction_asked_by") for details in counted]
    assert len(asked) == 1 and hangs_on == [None, "3" if title else "2"]
