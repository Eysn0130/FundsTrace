"""Only whole days of a case speak about a column of numbers (2026-12-29)."""
from datetime import date
from decimal import Decimal

from app.services.decisions import column_rows, column_statements
from test_amount_direction_rules import A, B, C, _csv, _import

HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "收付标志", "交易金额", "余额", "币种", "摘要", "交易流水号"]
M = "6200000000000008888"


def _book(own, moves, start="500.00", serial=0):
    """A statement whose balances run on; a move is (day and clock, signed amount, other party)."""
    rows, balance = [], Decimal(start)
    for at, (when, amount, other) in enumerate(moves):
        balance += Decimal(amount)
        rows.append([f"2026-05-{when}", own, "甲" + own[-2:], other, "乙", "进" if Decimal(amount) > 0 else "出", str(abs(Decimal(amount))),
                     str(balance), "CNY", "转账", f"{own[-3:]}{serial + at:09d}"])
    return rows


def _moves(*between, early="01", late="20"):
    """Payments with a stranger on both ends, so that the days between them are whole."""
    return [(f"{early} 09:00:00", "1.00", C), *between, (f"{late} 09:00:00", "2.00", C)]


D8, D9 = date(2026, 5, 8), date(2026, 5, 9)
LIST = [(D8, A, Decimal("10.10"), "out"), (D8, B, Decimal("20.20"), "out"), (D9, A, Decimal("30.30"), "out")]
A_MOVES = _moves(("08 10:00:00", "10.10", M), ("09 10:00:00", "30.30", M))
B_MOVES = _moves(("08 11:00:00", "20.20", M))


def _case(client, make_case, name, *books):
    cid = make_case(name)
    for at, rows in enumerate(books):
        _import(client, cid, f"{at}.csv", _csv(HEAD, rows))
    return int(cid)


def _states(case_id, rows=LIST, currency="CNY"):
    found = column_statements.read(case_id, currency, rows, book=M)
    return [row.state for row in column_rows.join(rows, *found, column_rows.PARTY, book=M)]


def test_rows_join_the_payments_of_whole_statements(client, make_case):
    cid = _case(client, make_case, "整", _book(A, A_MOVES), _book(B, B_MOVES))
    found = column_statements.read(cid, "CNY", LIST, book=M)
    assert found.whole == {(A, D8), (B, D8), (A, D9)} and (D8, M, Decimal("10.10"), "in") in found.statements[A]
    assert _states(cid) == ["joined"] * 3
    assert _states(cid, currency="USD") == ["no_whole_statement"] * 3


def test_days_near_a_missing_row_do_not_speak(client, make_case):
    broken = _book(A, _moves(("06 10:00:00", "5.00", C), ("08 10:00:00", "10.10", M), ("09 10:00:00", "30.30", M)))
    del broken[1]  # The balances now jump two days before the payment.
    cid = _case(client, make_case, "缺", broken, _book(B, B_MOVES))
    assert _states(cid) == ["no_whole_statement", "joined", "no_whole_statement"]


def test_the_ends_of_a_statement_do_not_speak(client, make_case):
    cid = _case(client, make_case, "端", _book(A, _moves(*A_MOVES[1:-1], early="07")), _book(B, B_MOVES))
    assert _states(cid) == ["no_whole_statement", "joined", "no_whole_statement"]


def test_a_payment_seen_in_another_book_takes_the_proof_away(client, make_case):
    other = _book("6200000000000007777", _moves(("08 10:00:00", "10.10", M)))
    cid = _case(client, make_case, "旁", _book(A, A_MOVES), _book(B, B_MOVES), other)
    assert _states(cid) == ["shown_in_another_book", "joined", "joined"]


def test_nothing_to_ask(client, make_case):
    assert column_statements.read(int(make_case("空")), "CNY", []) == ({}, set())
