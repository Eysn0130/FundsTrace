"""F85 (amount-sign-reading-v8): how an account is written never takes a posting out of the statistics.

User ruling of 2026-12-24. A row whose amount and direction are read and whose
own account or card is written counts, in every carrier and registered bank
layout alike. The other account only says who the other side was: it is kept as
written, and a blank or all-zero cell names nobody. No cell chooses how the
table is read. Every table is synthetic.
"""
from decimal import Decimal
import io
from zipfile import ZipFile

import pytest

from app import table_amount_sign, table_import, table_structure_reading
from test_signed_amount_direction import (NATIVE31, UNIFORM37_CSV, _bank39, _csv, _dispositions, _import, _money_flows,
                                          _named, _native, _records, _uniform, _xlsx)

BANK39 = sorted(table_import.BANK_FEEDBACK_39_COLUMNS)
LEDGER = ["交易时间", "本方账号", "本方卡号", "对方账号", "收付标志", "交易金额", "账户余额"]
CARDS = ["交易时间", "交易账号", "交易卡号", "对方账号", "对方卡号", "收付标志", "交易金额", "账户余额"]
# What the cell writes, and what the flow keeps of it.
OTHERS = [("0000200002", "0000200002"), ("ZFB2088-1", "ZFB2088-1"), ("6222****1234", "6222****1234"), ("", ""),
          ("0", ""), ("0000000000", ""), ("合成对手", "合成对手"), ("无", ""), ("NULL", ""), ("-", ""),
          ("6233 0000 0000 0101", "6233 0000 0000 0101")]


def statement(kind, others=tuple(cell for cell, _ in OTHERS), **own):
    """(own account, header, rows): one posting of 1.10, 2.10 ... for each other account, in and out in turn."""
    rows, balance = [], Decimal("9000.00")
    for number, other in enumerate(others):
        amount, received = Decimal(number + 1) + Decimal("0.10"), number % 2 == 0
        balance += amount if received else -amount
        clock = f"2030-03-04 09:10:{number:02d}"
        shared = {"交易时间": clock, "交易金额": str(amount), "交易余额": str(balance)}
        flag = "进" if received else "出"
        if kind == "bank39":
            record = _bank39(**shared, 收付标志=flag, 交易对手账卡号=other, 交易流水号=f"SYN-{number}", 日志号=f"SYN-L{number}")
        elif kind == "native31":
            record = _native(**shared, 收付标志=flag, 交易对手账卡号=other, 交易流水号=f"SYN-{number}")
        elif kind == "uniform37":
            # The voucher number is another number than the transaction's (blank, one digit or nine).
            record = _uniform(**shared, 借贷标志="贷" if received else "借", 交易对方账号=other, 交易流水号=f"SYN-{number}",
                              凭证号=("", "1", f"00098{number:02d}23")[number % 3])
        else:
            record = {"交易时间": clock, "本方账号": "0000100001", "本方卡号": "", "交易账号": "0000100001", "交易卡号": "0000400004",
                      "对方账号": other, "收付标志": flag, "交易金额": str(amount), "账户余额": str(balance)}
        rows.append({**record, **own})
    header = {"bank39": BANK39, "native31": NATIVE31, "uniform37": UNIFORM37_CSV, "cards": CARDS}.get(kind, LEDGER)
    account = {"bank39": "0000300000003", "uniform37": "0000810"}.get(kind, "0000100001")
    return account, header, _named(header, rows)


def expected(own, others=tuple(kept for _, kept in OTHERS)):
    return sorted((other, own, f"{number + 1}.10") if number % 2 == 0 else (own, other, f"{number + 1}.10")
                  for number, other in enumerate(others))


def booked(client, case_id):
    """(payer, payee, amount) as written: a masked number is one node per holder, named after it."""
    return sorted((payer.partition("·")[0], payee.partition("·")[0], amount) for payer, payee, amount in _money_flows(client, case_id))


def carried(carrier, header, rows, title):
    lines = [[title, *[""] * (len(header) - 1)], header] if title else [header]
    if carrier == "xlsx":
        return "synthetic.xlsx", _xlsx(lines[0], [*lines[1:], *rows], text=True)
    raw = _csv(lines[0], [*lines[1:], *rows])
    if carrier == "csv":
        return "synthetic.csv", raw
    packed = io.BytesIO()
    with ZipFile(packed, "w") as archive:
        archive.writestr("synthetic.csv", raw)
    return "synthetic.zip", packed.getvalue()


@pytest.mark.parametrize("title", ["", "合成账户交易明细"], ids=["", "titled"])
@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("kind", ["ledger", "cards", "bank39", "native31", "uniform37"])
def test_every_posting_counts_whatever_its_other_account_writes(client, make_case, kind, carrier, title):
    own, header, rows = statement(kind)
    if kind == "bank39":  # a summary that once chose the reading of the whole workbook
        assert {row[header.index("摘要说明")] for row in rows} == {"本行ATM取款 1A2 3"}
    case_id = make_case()
    view, job = _import(client, case_id, *carried(carrier, header, rows, title))
    assert job["result"]["ok"] == len(rows)
    assert view["table_summary"]["reason_counts"] == {"transaction_valid": len(rows), **({"preamble": 1} if title else {})}
    assert booked(client, case_id) == expected(own)


@pytest.mark.parametrize("carrier", ["csv", "xlsx", "zip"])
@pytest.mark.parametrize("kind,cleared,card", [
    ("ledger", {"本方账号": "", "本方卡号": "0000400004"}, "0000400004"), ("cards", {"交易账号": ""}, "0000400004"),
    ("bank39", {"交易账号": ""}, "0000500000005"), ("native31", {"交易账号": "", "交易卡号": "0000400004"}, "0000400004"),
    ("uniform37", {"本方账号": ""}, "0000820")], ids=["ledger", "cards", "bank39", "native31", "uniform37"])
def test_a_row_without_its_own_account_counts_by_its_card(client, make_case, kind, cleared, card, carrier):
    _, header, rows = statement(kind, **cleared)
    case_id = make_case()
    _, job = _import(client, case_id, *carried(carrier, header, rows, ""))
    assert job["result"]["ok"] == len(rows)
    assert booked(client, case_id) == expected(card)


def test_a_row_that_names_no_own_account_or_card_and_shows_no_balance_still_waits(client, make_case):
    _, header, rows = statement("ledger")
    rows[3][header.index("本方账号")] = rows[3][header.index("账户余额")] = ""
    case_id = make_case()
    view, job = _import(client, case_id, *carried("csv", header, rows, ""))
    assert job["result"]["ok"] == len(rows) - 1
    assert _records(client, case_id, view)[5]["reason_code"] == "missing_identity"


def test_a_workbook_an_earlier_program_registered_by_its_summaries_keeps_its_reading(client, database, make_case, monkeypatch):
    """Its source stays v181 through a cold reopening; the same original previewed anew counts every row."""
    own, header, rows = statement("bank39")
    name, blob = carried("xlsx", header, rows, "")
    case_id = make_case()
    with monkeypatch.context() as former:
        former.setattr(table_structure_reading, "fixed_headings", lambda: False)
        former.setattr(table_amount_sign, "VERSION", 7)
        former.setattr(table_amount_sign, "READING", "amount-sign-reading-v7")
        view, job = _import(client, case_id, name, blob)
    assert view["table_summary"]["profile"] == table_import.BANK_FEEDBACK39_WORKBOOK_PROFILE
    counted = job["result"]["ok"]
    assert 0 < counted < len(rows)
    with database._lock:
        database._con.close()
        database._con = None
    assert sum(kept == "imported" for kept in _dispositions(client, case_id, view).values()) == counted
    [source] = database.q_raw("select parser_version, readings_json from import_sources where case_id=?", [case_id])
    assert source["parser_version"] == table_import.BANK_FEEDBACK39_WORKBOOK_PROFILE and "amount-sign-reading-v7" in source["readings_json"]

    fresh = make_case("Synthetic case previewed anew")
    again, job = _import(client, fresh, name, blob)
    assert job["result"]["ok"] == len(rows) and booked(client, fresh) == expected(own)
