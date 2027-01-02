"""A balance beside words of a debt may be money owed (F91): the table asks which way it moves. All data is synthetic."""
import json

import pytest

from app import owed_tables, table_amount_sign, table_import

OWN, OTHER = "6222000000000018", "6222000000000026"
MOVES = (("50.00", "50.00"), ("100.00", "150.00"), ("30.00", "120.00"), ("20.00", "140.00"))
HELD = [("100.00", "in"), ("30.00", "out"), ("20.00", "in")]


def _parse(*lines, version=True, unit=None):
    raw = "\n".join(lines) + "\n"
    plan = table_import.parse(raw.encode(), suffix=".csv", _auto_event_profile=True, _retain_physical_csv=True, _unit_statement=unit,
                              _ordinary_source_posting=True, _structure_reading=version, _amount_sign=True)
    moved = [(format(row["amount"], ".2f"), "out" if row["payer_account"].startswith("6222") and row["payer_account"] != OTHER else "in")
             for row in plan["rows"]]
    asked = [json.loads(record["details"][table_amount_sign.QUESTION])["reason"] for record in plan["records"]
             if record["disposition"] == "accepted" and table_amount_sign.QUESTION in record["details"]]
    return moved, asked


def _table(own=OWN, flags=None, before=None, signs=("", "", "", "")):
    head = ["交易时间", "本方账号", "对方账号", *(["收付标志"] if flags else []), "交易金额", *([f"交易前{before}", f"交易后{before}"] if before else ["余额"])]
    rows, last = [], "0.00"
    for day, (amount, balance) in enumerate(MOVES, 1):
        rows.append([f"2024-01-0{day} 10:00:00", own, OTHER, *([flags[day - 1]] if flags else []), signs[day - 1] + amount,
                     *([last] if before else []), balance])
        last = balance
    return [",".join(row) for row in [head, *rows]]


@pytest.mark.parametrize("above", ("贷款账户明细", "账户类型：贷款账户", "账户用途：贷款",
                                   "代扣贷款账户：6222000000000099", "欠款明细", "个人活期账户明细（含贷款入账）"))
def test_a_balance_beside_words_of_a_debt_reads_as_held_and_asks_once(above):
    assert _parse(above, *_table()) == (HELD, [table_amount_sign.DEBT_REASON])


def test_the_name_of_a_holder_speaks_of_no_debt():
    # A lender has ordinary accounts too: its name says nothing of this one. Nothing else does either, so the table still asks.
    assert _parse("户名：合成小额贷款有限公司", *_table()) == (HELD, [owed_tables.COUNTED[owed_tables.WAITS["held"]]])


def test_a_table_without_a_debt_asks_nothing_where_it_names_a_deposit():
    assert _parse("个人活期账户明细", *_table()) == (HELD, [])
    # Only the balance gives the direction, and 账户明细 says of no balance that it is money held (2026-12-29).
    assert _parse("账户明细", *_table()) == (HELD, [owed_tables.COUNTED[owed_tables.WAITS["held"]]])


def test_flags_decide_their_own_rows_and_the_others_still_ask():
    moved, asked = _parse("贷款账户明细", *_table(flags=("支出", "支出", "收入", "支出")))
    assert moved == [("50.00", "out"), ("100.00", "out"), ("30.00", "in"), ("20.00", "out")] and table_amount_sign.DEBT_REASON not in asked
    moved, asked = _parse("欠款明细", *_table(flags=("收入", "", "", "")))
    assert moved == [("50.00", "in"), *HELD] and table_amount_sign.DEBT_REASON in asked
    # Another account of the table without a flag.
    first, second = _table(flags=("收入", "收入", "支出", "收入")), _table(own="6222000000000034", flags=("", "", "", ""))
    moved, asked = _parse("欠款明细", *first, *second[1:])
    assert moved[4:] == HELD and table_amount_sign.DEBT_REASON in asked


def test_balances_on_both_sides_and_signs_ask_too():
    for table in (_table(before="账面余额"), _table(before="余额"), _table(signs=("+", "+", "-", "+"))):
        moved, asked = _parse("欠款明细", *table)
        assert moved[-3:] == HELD and table_amount_sign.DEBT_REASON in asked


def test_an_earlier_reading_asks_nothing():
    assert _parse("贷款账户明细", *_table(), version=13, unit=3) == (HELD, [])


def test_the_question_waits_for_a_counted_row_that_asks_nothing_else():
    # The first row counts not at all: another says it.
    for time in ("2024-13-01 10:00:00", ""):
        head, first, *rest = _table()
        moved, asked = _parse("贷款账户明细", head, time + first[first.index(","):], *rest)
        assert moved == HELD[-len(moved):] and table_amount_sign.DEBT_REASON in asked
    # The first row asks about its currency, or its status: it still does.
    signed = _table(signs=("+", "+", "-", "+"))
    for name, words in (("币种", ("ZZZ", "人民币", "人民币", "人民币")), ("交易状态", ("挂账", "成功", "成功", "成功"))):
        table = [f"{line},{cell}" for line, cell in zip(signed, (name, *words))]
        plain, before = _parse("账户明细", *table)
        moved, asked = _parse("贷款账户明细", *table)
        assert moved == plain and sorted(asked) == sorted([*before, table_amount_sign.DEBT_REASON]) and before


def test_a_row_a_closing_note_withholds_passes_the_question_on():
    head, *rows = [line.rsplit(",", 1)[0] for line in _table(signs=("", "", "-", ""))]
    moved, asked = _parse("贷款账户明细", head, *rows, "以上第3行交易失败,,,")
    assert len(moved) == 3 and table_amount_sign.DEBT_REASON in asked
    moved, asked = _parse("贷款账户明细", *_table(), "以上第4行交易失败,,,,")
    assert moved == HELD[1:] and asked == [table_amount_sign.DEBT_REASON]


def test_accounts_written_on_both_sides_ask_nothing():
    head = "交易时间,付款方账号,收款方账号,交易金额"
    assert _parse("贷款账户明细", head, f"2024-01-01 10:00:00,{OWN},{OTHER},50.00") == ([("50.00", "out")], [])
