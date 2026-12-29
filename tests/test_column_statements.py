"""Only whole days of a case speak about a column of numbers (2026-12-29)."""
from datetime import date
from decimal import Decimal

from app.services.decisions import column_facts, column_statements
from test_amount_direction_rules import A, B, C, _csv, _import

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "摘要", "交易流水号"]
M = "6200000000000008888"
D3, D4 = date(2026, 5, 3), date(2026, 5, 4)
LIST = [(D3, A, Decimal("10.10"), "out"), (D3, B, Decimal("20.20"), "out"), (D4, A, Decimal("30.30"), "out")]


def _book(own, moves, start="500.00", serial=0):
    """A statement whose balances run on; a move is (day and clock, signed amount, other party)."""
    rows, balance = [], Decimal(start)
    for at, (when, amount, other) in enumerate(moves):
        balance += Decimal(amount)
        rows.append([f"2026-05-{when}", own, "甲" + own[-2:], other, "乙", "进" if Decimal(amount) > 0 else "出", str(abs(Decimal(amount))),
                     str(balance), "CNY", "转账", f"{own[-3:]}{serial + at:09d}"])
    return rows


A_MOVES = [("01 09:00:00", "1.00", C), ("03 10:00:00", "10.10", M), ("04 10:00:00", "30.30", M), ("06 09:00:00", "2.00", C)]
B_MOVES = [("02 09:00:00", "3.00", C), ("03 11:00:00", "20.20", M), ("05 09:00:00", "4.00", C)]


def _case(client, make_case, name, *books):
    cid = make_case(name)
    for at, rows in enumerate(books):
        _import(client, cid, f"{at}.csv", _csv(HEAD, rows))
    return int(cid)


def test_whole_statements_prove_the_other_side(client, make_case):
    cid = _case(client, make_case, "整", _book(A, A_MOVES), _book(B, B_MOVES))
    got = column_statements.read(cid, "CNY", LIST)
    assert (len(got.rows), got.left_out) == (3, 0)
    assert got.statements[A] == [(D3, M, Decimal("10.10"), "in"), (D4, M, Decimal("30.30"), "in")]
    assert column_facts.party(M, got.rows, got.statements, {})[:2] == (column_facts.PROVED, column_facts.PARTY)
    assert column_facts.listed(got.rows, got.statements)[:2] == (column_facts.PROVED, column_facts.OTHER)


def test_a_day_with_a_missing_row_does_not_speak(client, make_case):
    broken = _book(A, A_MOVES)
    del broken[1]  # The balances now jump between the first and the fourth.
    cid = _case(client, make_case, "缺", broken, _book(B, B_MOVES))
    got = column_statements.read(cid, "CNY", LIST)
    assert (got.rows, got.left_out) == ([LIST[1]], 2) and A not in got.statements


def test_the_ends_of_a_statement_and_another_currency_do_not_speak(client, make_case):
    cid = _case(client, make_case, "端", _book(A, A_MOVES[1:3]), _book(B, B_MOVES))
    assert column_statements.read(cid, "CNY", LIST).rows == [LIST[1]]
    assert column_statements.read(cid, "USD", LIST) == ([], 3, {})


def test_a_book_beside_the_list_speaks_with_all_its_rows(client, make_case):
    moves = [("01 09:00:00", "9.00", C), ("03 10:00:00", "-10.10", A), ("03 11:00:00", "-20.20", B), ("03 12:00:00", "-7.00", C), ("05 09:00:00", "1.00", C)]
    cid = _case(client, make_case, "旁", _book(M, moves))
    assert column_statements.read(cid, "CNY", LIST).statements == {}
    got = column_statements.read(cid, "CNY", LIST, others=True)
    assert len(got.statements[M]) == 3 and column_facts.listed(LIST, got.statements)[:2] == (column_facts.SUPPORTED, column_facts.OTHER)
    assert column_statements.read(cid, "CNY", LIST, others=True, without=(M,)).statements == {}


def test_nothing_to_ask(client, make_case):
    assert column_statements.read(int(make_case("空")), "CNY", []) == ([], 0, {})
