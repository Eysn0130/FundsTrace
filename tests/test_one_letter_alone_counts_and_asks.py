"""A column that writes only D (ruling of 2026-12-29): the heading that explains it settles it; elsewhere the rows count and the table asks once."""
import io
import json

import pytest

from app import db, table_import
from test_balance_before_or_after import OTHER
from test_import_balance_rule import _booked, _ways
from test_one_answer_turns_the_table import asking
from test_row_direction_answer import settle

OWN = "6200990000000000001"


def read(heading, letters, amounts=None):
    lines = [f'交易时间,交易金额,"{heading}",本方账号,对方账号']
    lines += [f"2024-03-{n:02d} 09:30:05,{(amounts or {}).get(n, f'{10 + n}.00')},{letter},{OWN},{6000990000000000100 + n}" for n, letter in enumerate(letters, 1)]
    plan = table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")
    ways = {row["trade_time"].day + 1: "out" if row["payer_account"] == OWN else "in" for row in plan["rows"]}
    asked = {record["source_row"]: json.loads(found)["reason"] for record in plan["records"] if (found := record["details"].get("amount_sign_question"))}
    return ways, asked


@pytest.mark.parametrize("heading", ["交易方向(D:借|C:贷)", "借贷方向“D”-借“C”-贷", "Debit/Credit", "D/C", "DR/CR"])
def test_a_heading_that_explains_the_letter_settles_it(heading):
    assert read(heading, "DDDDD") == (dict.fromkeys(range(2, 7), "out"), {})


@pytest.mark.parametrize("heading", ["借贷标志", "收付标志", "交易方向"])
def test_under_a_plain_heading_the_rows_count_and_the_table_asks_once(heading):
    ways, asked = read(heading, "DDDDD")
    assert ways == dict.fromkeys(range(2, 7), "out")
    assert list(asked) == [2] and asked[2].startswith(table_import.table_amount_sign.LONE_REASON)


def test_a_minus_beside_the_letter_still_waits():
    ways, asked = read("借贷标志", "DDDDD", {3: "-13.00"})
    assert ways == {2: "out", 3: "out", 5: "out", 6: "out"} and 4 in asked


@pytest.mark.parametrize("heading,meaning", [
    ("交易方向(D:借|C:贷)", "debit"), ("Debit/Credit", "debit"), ("CR/DR", "debit"), ("D/J", "dj"), ("借贷标志(D-贷,J-借)", "dj"),
    ("借贷标志", None), ("标志(D:贷,C:借)", None), ("标志(D:借,J:贷)", None), ("Card/Code", None), ("Description", None)])
def test_what_a_heading_explains(heading, meaning):
    assert table_import.table_amount_sign.letter_explained(heading) == meaning


def test_one_answer_turns_the_table_and_taking_it_back_restores_it(client, make_case):
    lines = ["交易时间,交易金额,本方账号,对方账号,收付标志"] + [f"2024-03-{n:02d},{10 + n}.00,{OWN},{OTHER},D" for n in range(1, 6)]
    case = _booked(client, make_case("SYN one letter"), ("\n".join(lines) + "\n").encode())["case_id"]
    before, asked = _ways(case), asking(case)
    assert set(before.values()) == {"out"} and len(before) == 5 and list(asked) == [2]
    settle(client, db, case, "in", row=2)
    assert _ways(case) == dict.fromkeys(before, "in") and not asking(case).keys() - {2}
    settle(client, db, case, None, row=2)
    assert (_ways(case), asking(case)) == (before, asked)
