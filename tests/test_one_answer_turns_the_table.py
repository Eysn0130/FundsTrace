"""One answer about a table whose balances alone tell its directions turns every row, those no balance reaches as well (review of 2026-12-29)."""
import json

import pytest

from app import db, table_amount_sign
from test_balance_before_or_after import HEAD, OTHER, OWN
from test_import_balance_rule import _booked, _ways
from test_row_direction_answer import settle


def asking(case):
    return {row["source_row"]: json.loads(json.loads(row["details_json"])["amount_sign_question"])["reason"]
            for row in db.q_raw("select source_row,details_json from import_records where case_id=? order by record_no", [case])
            if "amount_sign_question" in row["details_json"]}


def six_days(codes, amounts=(100, 107, 114, 121, 128, 135)):
    """In, out, in, out ... on six days; every balance after its payment, so that none reaches the first."""
    stands, lines = 80000, [HEAD + ",收付标志"]
    for n, amount in enumerate(amounts):
        stands += amount if n % 2 == 0 else -amount
        lines.append(f"2024-03-0{n + 1},{amount},{OWN},{stands},{OTHER},{codes[n % 2]}")
    return ("\n".join(lines) + "\n").encode()


@pytest.mark.parametrize("codes", [("3", "4"), ("1", "2")])
def test_the_answer_turns_the_first_row_too_and_no_question_comes_back(client, make_case, codes):
    case = _booked(client, make_case("SYN six days"), six_days(codes))["case_id"]
    before, asked = _ways(case), asking(case)
    assert before == {2: "in", 3: "out", 4: "in", 5: "out", 6: "in", 7: "out"} and len(asked) == 1
    [row] = asked
    settle(client, db, case, "in" if before[row] == "out" else "out", row=row)
    assert _ways(case) == {row: "in" if way == "out" else "out" for row, way in before.items()}
    assert not asking(case).keys() - {row}
    settle(client, db, case, None, row=row)
    assert (_ways(case), asking(case)) == (before, asked)


def test_a_row_at_the_edge_turns_with_the_others_and_keeps_its_question(client, make_case):
    """Equal sums on three days, and nothing says that the balance is money held: the last may stand either way."""
    lines = [HEAD] + [f"2024-03-0{n},100,{OWN},{balance},{OTHER}" for n, balance in ((4, 5000), (5, 4900), (6, 4800))]
    case = _booked(client, make_case("SYN edge and debt"), ("\n".join(lines) + "\n").encode())["case_id"]
    before, asked = _ways(case), asking(case)
    [edge] = [row for row, why in asked.items() if why.startswith(table_amount_sign.EDGE_REASON)]
    [table] = [row for row, why in asked.items() if why.startswith("原表没有写明余额")]
    settle(client, db, case, "in", row=table)
    assert set(_ways(case).values()) == {"in"} and _ways(case).keys() == before.keys() and edge in asking(case)
    settle(client, db, case, "out", row=edge)
    assert _ways(case) == {row: "out" if row == edge else "in" for row in before}
