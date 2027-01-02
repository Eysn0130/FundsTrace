from datetime import datetime
from decimal import Decimal
from app import table_amount_sign as s, table_import as t


def fact(n, when, amount, flag, balance=None, peer="0000SYNB",
         text="转账", header=1):
    raw = [when, "0000SYNA", peer, amount, flag, balance, "CNY", text]
    negative = amount.startswith("-")
    sign = s.classify(
        negative=negative, flag=flag, signed=False, sign_direction=None,
        off=False, text=text, kind="", coded=False)
    notes = {}
    t._amount_sign_fact(
        raw, {}, notes, sign,
        [s.CONFLICT] if negative and flag == "in" else [],
        amount=Decimal(amount),
        fields={"self_account": raw[1], "counter_account": peer},
        currency="CNY",
        times=[datetime.fromisoformat("2031-07-" + when)],
        zoned=None, balance=Decimal(balance) if balance else None,
        before=None, text=text, negative=negative, coded=False,
        book={"table": 2}, success="yes")
    return dict(
        notes[s.FACT], path="S", row=n, header=header, strict=False,
        cells=s.cells_digest(raw), chain_balance=balance is not None)


def test_other_header_explains_drop():
    rows = [
        fact(2, "11 17:00", "2", "in", "100"),
        fact(3, "12", "17.23", "out", "82.77"),
        fact(4, "12", "17.23", "in", "100", text="冲正"),
        fact(5, "12", "17.23", "in", "100", text="冲正"),
        fact(6, "12", "17.23", "out", "82.77"),
        fact(7, "13 10:00", "3", "out", "79.77"),
        fact(9, "13 08:00", "17.23", "out", "82.77",
             "0000SYNC", header=8),
    ]
    d = s.decide(rows, set())["direction"]
    assert {n for (_, n), v in d.items() if v[0] == "pair"} == {
        3, 4, 5, 6}


def test_interval_preserves_return_mark():
    rows = [
        fact(2, "01", "10", "in"),
        fact(3, "12", "17.23", "in", text="冲正"),
        fact(4, "12", "17.23", "in", text="冲正"),
        fact(5, "12", "10", "out"),
        fact(6, "12", "-10", "in"),
    ]
    mark = s.decide(rows, set())["marks"]["S", 6]
    assert mark["role"] is None and mark["suspect"][0] == 2


def test_preserve_minus_warning():
    amounts = ["3", "3", "10", "17.23", "17.23", "17.23",
               "-17.23", "-17.23"]
    rows = [
        fact(i, f"{i-1:02d}" if i < 5 else "12", a,
             "in" if i in (6, 7) else "out",
             text="冲正" if i in (6, 7) else "转账")
        for i, a in enumerate(amounts, 2)
    ]
    assert s.decide(rows, set())["marks"]["S", 9]["why"] == s.MINUS_REASON
