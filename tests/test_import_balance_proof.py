"""The balance-chain proof of an import region's amount and balance columns (synthetic rows only)."""
from decimal import Decimal, InvalidOperation

from app.import_balance_proof import Combination, MIN_STEPS, prove


def money(text):
    try:
        return Decimal(text) if text not in (None, "") else None
    except InvalidOperation:
        return None


def direction(text):
    return {"收": "in", "付": "out"}.get(text)


AMOUNTS = ["100.00", "20.50", "33.00", "7.25", "64.10", "12.00"]


def ledger(count=MIN_STEPS + 1, start="1000.00", reverse=False, available=False):
    """Rows of columns 1 amount, 2 flag, 3 balance, 4 another money column (a fee or an available balance)."""
    rows, balance = [], Decimal(start)
    for n in range(count):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        flag = "收" if n % 2 == 0 else "付"
        balance += amount if flag == "收" else -amount
        other = balance - Decimal("50.00") if available else Decimal("1.00")
        rows.append({1: str(amount), 2: flag, 3: str(balance), 4: str(other)})
    return rows[::-1] if reverse else rows


AMOUNT_BALANCE = Combination(1, None, None, 3, 2)
OTHER = [Combination(1, None, None, 4, 2), Combination(4, None, None, 3, 2), Combination(3, None, None, 1, 2)]


def test_exactly_one_closing_combination_decides_the_columns():
    proof = prove(ledger(), [AMOUNT_BALANCE, *OTHER], money=money, direction=direction)
    assert proof.combination == AMOUNT_BALANCE and proof.steps == MIN_STEPS and proof.order == "forward"


def test_a_reversed_file_closes_backwards():
    proof = prove(ledger(reverse=True), [AMOUNT_BALANCE, *OTHER], money=money, direction=direction)
    assert proof.combination == AMOUNT_BALANCE and proof.order == "reverse"


def test_two_closing_combinations_prove_nothing():
    rows = ledger(available=True)   # column 4 runs parallel to column 3: it closes too
    assert prove(rows, [AMOUNT_BALANCE, Combination(1, None, None, 4, 2)], money=money, direction=direction) is None


def test_one_cent_off_breaks_the_proof():
    rows = ledger()
    rows[7][3] = str(Decimal(rows[7][3]) + Decimal("0.01"))
    assert prove(rows, [AMOUNT_BALANCE], money=money, direction=direction) is None


def test_too_little_evidence_proves_nothing():
    assert prove(ledger(MIN_STEPS), [AMOUNT_BALANCE], money=money, direction=direction) is None
    one_way = [{1: "10.00", 2: "收", 3: str(Decimal(1000) + 10 * n)} for n in range(1, MIN_STEPS + 3)]
    assert prove(one_way, [AMOUNT_BALANCE], money=money, direction=direction) is None


def test_a_blank_balance_carries_its_movement():
    rows = ledger(MIN_STEPS + 2)
    rows[5][3] = ""
    proof = prove(rows, [AMOUNT_BALANCE], money=money, direction=direction)
    # The blank row's movement is carried to the next written balance: one step fewer, still closed.
    assert proof.combination == AMOUNT_BALANCE and proof.steps == MIN_STEPS


def test_a_fee_column_beside_the_amount_is_not_pieced_together():
    rows, balance = [], Decimal("1000.00")
    for n in range(MIN_STEPS + 1):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        balance -= amount + Decimal("1.00")       # every debit also takes a fee written apart
        rows.append({1: str(amount), 2: "付", 3: str(balance), 4: "1.00"})
    assert prove(rows, [AMOUNT_BALANCE, *OTHER], money=money, direction=direction) is None


def test_split_income_and_expense_columns_close_as_a_pair():
    rows, balance = [], Decimal("500.00")
    for n in range(MIN_STEPS + 1):
        amount = Decimal(AMOUNTS[n % len(AMOUNTS)])
        income, expense = (amount, "") if n % 2 == 0 else ("", amount)
        balance += amount if n % 2 == 0 else -amount
        rows.append({1: str(income), 2: str(expense), 3: str(balance)})
    pair = Combination(None, 1, 2, 3, None)
    assert prove(rows, [pair, Combination(None, 2, 1, 3, None)], money=money, direction=direction).combination == pair


def test_each_own_account_closes_on_its_own():
    first, second = ledger(), ledger(start="50.00")
    rows = [{**row, 5: "SYN-A"} for row in first] + [{**row, 5: "SYN-B"} for row in second]
    assert prove(rows, [AMOUNT_BALANCE], money=money, direction=direction) is None   # one chain: broken
    proof = prove(rows, [AMOUNT_BALANCE], money=money, direction=direction, segment=lambda row: row[5])
    assert proof.combination == AMOUNT_BALANCE and proof.steps == 2 * MIN_STEPS
