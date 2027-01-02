"""A table under Chinese words whose heading is printed again in English further down (coordinator, 2026-12-29): a heading
that says less over the same columns takes nothing away; where the columns are not shown to be the same, the rows wait.

Read by hand, synthetic rows only."""
import io

import pytest

from app import table_import

HEAD = "账号,交易日期,交易金额,借贷标志,对方账号,对方户名,账户余额"
OWN = "6200990000000000001"


def rows():
    balance = 1000
    for n in range(6):
        amount = 10 * (n + 1)
        balance += amount if n % 2 == 0 else -amount
        yield f"{OWN},2024-03-0{n + 1},{amount}.00,{'借' if n % 2 else '贷'},600099000000000001{n},虚构{'甲乙丙丁戊己'[n]},{balance}.00"


def read(*lines):
    """[(day, amount, other party's account, its name)] and how many rows wait."""
    plan = table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True)
    side = lambda row: "payee" if row["payer_account"] == OWN else "payer"
    return [(f"{row['trade_time']:%Y-%m-%d}", str(row["amount"]), row[side(row) + "_account"], row[side(row) + "_name"]) for row in plan["rows"]], plan["stats"]["unresolved"]


WHOLE = [(f"2024-03-0{n + 1}", f"{10 * (n + 1)}.00", f"600099000000000001{n}", f"虚构{'甲乙丙丁戊己'[n]}") for n in range(6)]


@pytest.mark.parametrize("place", [0, 3])
@pytest.mark.parametrize("again", [
    "Account,Date,Amount,D/C,Party account,Party name,Balance", "Account,Date,Amount,D/C,Party account,,",
    "Account No,Transaction Date,Amount,Debit/Credit,Counterparty Account,Counterparty Name,Balance",
    "Account,Date,Amount,D/C,Other party account no,Other party name,Bal."])
def test_the_heading_in_english_takes_nothing_away(place, again):
    lines = list(rows())
    assert read(HEAD, *lines[:place], again, *lines[place:]) == (WHOLE, 0)


@pytest.mark.parametrize("again", [
    "Account,Date,Amount,D/C,Teller number,Branch,Balance",  # Another meaning over a column of numbers.
    "Account,Date,Amount,D/C,Party name,Party account,Balance", "Account,Date,D/C,Amount,Party account,Party name,Balance",
    "Account,Date,Amount(10K),D/C,Party account,Party name,Balance"])
def test_columns_that_are_not_shown_to_be_the_same_wait(again):
    lines = list(rows())
    assert read(HEAD, *lines[:3], again, *lines[3:]) == (WHOLE[:3], 3)


def test_the_same_words_over_other_cells_wait():
    lines = [line.split(",") for line in rows()]
    for line in lines[3:]:
        line[4], line[5] = line[5], line[4]
    lines = [",".join(line) for line in lines]
    assert read(HEAD, *lines[:3], "Account,Date,Amount,D/C,Party account,Party name,Balance", *lines[3:]) == (WHOLE[:3], 3)


def test_a_heading_in_english_that_is_read_whole_stands_by_itself():
    lines = [line.split(",") for line in rows()]
    for line in lines[3:]:
        line[2], line[6] = line[6], line[2]
    lines = [",".join(line) for line in lines]
    assert read(HEAD, *lines[:3], "账号,交易日期,账户余额,借贷标志,对方账号,对方户名,交易金额", *lines[3:]) == (WHOLE, 0)
