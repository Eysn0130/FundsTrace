"""Headings a bank template defines plainly, read only where no other column of the table is called so (2026-12-29)."""
import csv
import io

import pytest

from app import table_import

OWN = "6200990000000000001"
HEAD = ["交易时间", "账号", "收付标志", "交易金额", "余额", "对方账号"]


def _plan(head, more=None, flags=("收", "付")):
    held, out = 1000, io.StringIO()
    table = csv.writer(out)
    table.writerow([*([more[0]] if more else []), *head])
    for n in range(6):
        held += (10 + n) * (-1 if n % 2 else 1)
        table.writerow([*([more[1]] if more else []), f"2026-05-0{n + 1} 08:01:02", OWN, flags[n % 2], f"{10 + n}.00", f"{held}.00", f"62008800000000000{n + 10}"])
    return table_import.parse(io.BytesIO(out.getvalue().encode()), suffix=".csv", _structure_reading=True, _amount_sign=True, _source_name="a.csv")


def _values(plan):
    return [(str(row["amount"]), str(row["balance"]), row["payer_account"] == OWN) for row in plan["rows"]]


WORDS = [("余额", "交易后金额"), ("交易金额", "打印交易金额"), ("收付标志", "收款付款标志")]


@pytest.mark.parametrize("usual, word", WORDS)
def test_the_heading_reads_as_the_usual_one(usual, word):
    wanted = _values(_plan(HEAD))
    assert len(wanted) == 6 and _values(_plan([word if name == usual else name for name in HEAD])) == wanted
    if usual == "收付标志":
        assert _values(_plan([word if name == usual else name for name in HEAD], flags=("收款", "付款"))) == wanted


@pytest.mark.parametrize("usual, word", WORDS)
def test_beside_the_usual_heading_it_changes_nothing(usual, word):
    assert _values(_plan(HEAD, (word, "付款" if usual == "收付标志" else "99.00"))) == _values(_plan(HEAD))
