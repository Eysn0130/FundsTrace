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


def flagged(flags, *, balances=True, head=True, start=1000, serial=0):
    """The lines of a ledger with these flags; D and 贷 and 2 take money in, amounts 10, 20, 30 …"""
    lines, balance = ["账号,交易日期,交易金额,借贷标志,对方账号,对方户名" + (",账户余额" if balances else "")] * head, start
    for n, flag in enumerate(flags, 1):
        balance += 10 * n if flag in ("D", "贷", "2") else -10 * n
        lines.append(f"6200990000000000001,2024-03-{serial + n:02d},{10 * n}.00,{flag},600099000000000001{n},虚构{n}" + (f",{balance}.00" if balances else ""))
    return lines


def sides(lines, name="letters.csv"):
    plan = table_import.parse(io.BytesIO(("\n".join(lines) + "\n").encode()), suffix=".csv", _structure_reading=True, _amount_sign=True,
                              _source_name=name)
    return _sides(plan)


def _sides(plan):
    totals = (plan["stats"].get("currency_direction_totals") or {}).get("CNY", {})
    return totals.get("in", "0.00"), totals.get("out", "0.00"), plan["stats"]["unresolved"]


@pytest.mark.parametrize("other", ["X", "-", "/", "无", "冲", "1", "NULL"])
def test_another_sign_in_the_column_leaves_d_beside_j_received(other):
    """Of a column that writes D and J, D is never debit, whatever else stands in it; the other sign waits by itself."""
    assert sides(flagged(["D", "J", "D", other], balances=False)) == ("40.00", "20.00", 1)
    into, out, _ = sides(flagged(["D", "J", "D", "J", "D", "J", "D", other]))
    assert (into, out) in {("160.00", "120.00"), ("160.00", "200.00")}


@pytest.mark.parametrize("flags, second", [(["贷", "借", "贷"], ("40.00", "20.00")), (["2", "1", "2"], ("40.00", "20.00"))])
def test_a_second_table_in_other_signs_turns_no_letter(flags, second):
    into, out, waiting = sides(flagged(["D", "J"] * 3) + flagged(flags, serial=6, start=970))
    assert waiting == 0 and (into, out) == ("130.00", "140.00")


@pytest.mark.parametrize("balances", [True, False])
def test_a_table_with_d_alone_follows_the_pair_of_its_file(balances):
    import openpyxl

    for order in (1, -1):
        book = openpyxl.Workbook()
        book.remove(book.active)
        for name, flags in [("甲", ["D", "J"] * 3), ("乙", ["D", "D", "D"])][::order]:
            sheet = book.create_sheet(name)
            for line in flagged(flags, balances=balances):
                sheet.append(line.split(","))
        raw = io.BytesIO()
        book.save(raw)
        plan = table_import.parse(io.BytesIO(raw.getvalue()), suffix=".xlsx", _structure_reading=True, _amount_sign=True, _source_name="letters.xlsx")
        assert _sides(plan) == ("150.00", "120.00", 0)


def test_d_and_j_beside_c_wait_and_d_beside_c_alone_is_debit():
    assert sides(flagged(["D", "J", "C", "D"], balances=False)) == ("30.00", "0.00", 3)
    assert sides(flagged(["D", "C", "D"], balances=False)) == ("20.00", "40.00", 0)


def test_the_letters_are_the_written_direction_of_their_row():
    plan = table_import.parse(io.BytesIO(("\n".join(flagged(["D", "J"], balances=False)) + "\n").encode()), suffix=".csv",
                              _structure_reading=True, _amount_sign=True, _source_name="letters.csv")
    assert {record["details"]["direction_basis"] for record in plan["records"] if record["disposition"] == "accepted"} == {"explicit_direction"}
