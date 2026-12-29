"""J is 借 in pinyin and D beside it is 贷: read as that pair, or no row is where the balances say otherwise. Synthetic only."""
import io

import pytest

from app import table_import

MOVES = (("in", "100.00"), ("out", "40.00"), ("in", "12.50"), ("out", "7.25"), ("in", "33.00"), ("out", "3.10"))


def read(moves=MOVES, *, ways=("D", "J"), balances=True, owed=False, skip=()):
    """[(amount, direction read)] and how many rows wait, of a small ledger that writes ``ways`` for in and out."""
    balance, lines = 1000, ["账号,交易日期,交易金额,借贷标志,对方账号,对方户名" + (",账户余额" if balances else "")]
    for n, (way, amount) in enumerate(moves):
        balance += float(amount) if (way == "in") != owed else -float(amount)
        if n not in skip:
            lines.append(f"6200990000000000001,2024-03-0{n + 1},{amount},{ways[way == 'out']},600099000000000001{n},虚构{n}"
                         + (f",{balance:.2f}" if balances else ""))
    plan = table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name="letters.csv")
    totals = (plan["stats"].get("currency_direction_totals") or {}).get("CNY", {})
    return plan["stats"]["accepted"], totals.get("in", "0.00"), totals.get("out", "0.00"), plan["stats"]["unresolved"]


def test_the_balances_read_d_as_received_beside_j():
    assert read() == (6, "145.50", "50.35", 0)


def test_a_row_left_out_does_not_turn_the_others():
    assert read(skip=(2,)) == (5, "133.00", "50.35", 0)


@pytest.mark.parametrize("ways", [("D", "J"), ("d", "j")])
def test_without_balances_the_pair_itself_says_which_is_which(ways):
    assert read(ways=ways, balances=False) == (6, "145.50", "50.35", 0)


def test_a_j_beside_a_word_or_beside_c_is_no_such_pair():
    assert read(ways=("C", "J"), balances=False) == (3, "145.50", "0.00", 3)


@pytest.mark.parametrize("ways, owed", [(("J", "D"), False), (("D", "J"), True)])
def test_balances_that_move_against_the_letters_may_be_a_debt_and_turn_no_row(ways, owed):
    assert read(ways=ways, owed=owed) == (0, "0.00", "0.00", 6)


@pytest.mark.parametrize("ways", [("C", "D"), ("CR", "DR"), ("贷", "借"), ("收", "付")])
@pytest.mark.parametrize("balances", [True, False])
def test_letters_and_words_of_one_language_read_as_before(ways, balances):
    assert read(ways=ways, balances=balances) == (6, "145.50", "50.35", 0)
