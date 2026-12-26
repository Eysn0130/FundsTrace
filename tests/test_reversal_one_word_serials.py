"""A table that writes one word in every cell of its serial column states no number, and pairs its reversals without one."""
import pytest

from test_case_reversals import _dots, _load
from test_reversal_cited_number import B, C, CITED, _gone, _row

WORD = "ABCD"
OPEN = _row("01-05 10:00:00", "进", "5.00", "105.00", C, WORD)
LATER = _row("01-15 10:00:00", "进", "1.00", "106.00", C, WORD)


def _out(time, balance, other=B, text="消费"):
    return _row(f"01-10 {time}", "出", "20.00", balance, other, WORD, text)


def _back(time, balance, way="进", amount="20.00", other=B, text="冲正"):
    return _row(f"01-10 {time}", way, amount, balance, other, WORD, text)


CASES = {
    "one payment": ([_out("10:00:00", "85.00"), _back("10:00:30", "105.00")], 0),
    "with the flag of the payment": ([_out("10:00:00", "85.00"), _back("10:00:30", "105.00", "出", "-20.00")], 0),
    "paid and reversed twice": ([_out("10:00:00", "85.00"), _back("10:00:10", "105.00"), _out("10:00:20", "85.00"), _back("10:00:40", "105.00")], 0),
    "twice, with the flag of the payment": ([_out("10:00:00", "85.00"), _back("10:00:10", "105.00", "出", "-20.00"),
                                              _out("10:00:20", "85.00"), _back("10:00:40", "105.00", "出", "-20.00")], 0),
    "paid twice, then one reversed": ([_out("10:00:00", "85.00"), _out("10:00:20", "65.00"), _back("10:00:40", "85.00")], 1),
    "paid twice, then both reversed": ([_out("10:00:00", "85.00"), _out("10:00:20", "65.00"), _back("10:00:40", "85.00"), _back("10:00:50", "105.00")], 0),
    "paid again to someone else before the reversal": ([_out("10:00:00", "85.00"), _out("10:00:20", "65.00", C), _back("10:00:40", "85.00")], 1),
    "reversed, then paid to someone else": ([_out("10:00:00", "85.00"), _back("10:00:20", "105.00"), _out("10:00:40", "85.00", C)], 1),
    "all in one minute without seconds": ([_out("10:00", "85.00"), _back("10:00", "105.00"), _out("10:00", "85.00", C)], 1),
}


SOMEONE_ELSE = [why for why in CASES if "someone else" in why]


@pytest.mark.parametrize("cited", ["", "原交易流水号" + CITED], ids=["names no number", "names a number no row has"])
@pytest.mark.parametrize("word", [WORD, "0", "0000", ""], ids=["a word", "a zero", "zeros", "blank"])
@pytest.mark.parametrize("why", CASES)
def test_a_reversal_pairs_by_party_amount_and_balance_where_no_row_has_a_number(client, make_case, why, word, cited):
    rows, left = CASES[why]
    case = make_case(why)
    # The next row starts from the balance the last of these left.
    later = [*LATER[:7], f"{float(rows[-1][7]) + 1:.2f}", *LATER[8:]]
    _load(client, case, a=[[*row[:-2], row[-2] + (cited if row[-2] == "冲正" else ""), word] for row in [OPEN, *rows, later]])
    gone = _gone(client, case)
    print("##", why, repr(word), bool(cited), len(gone), left, _dots(client, case))
    assert (len(gone), _dots(client, case)) == (left, 0)
    if why in SOMEONE_ELSE:
        assert C in gone[0] and B not in gone[0]
