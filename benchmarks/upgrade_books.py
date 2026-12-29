"""Immutable synthetic inputs for FT1-UPGRADE-021.

Short-number generator and physical columns from the train at 93fd4026
(test_ledger_identity, test_ledger_identity_listed and test_one_payment_many_prints).
The extended reference numbers in 6af298ec are a separate experiment.
"""
from datetime import datetime, timedelta
from decimal import Decimal


ACCOUNT, CARD = "6230000000000101", "6222000011110001"
PAYER, THIRD = "6217000000000009", "6230000000000226"
COUNTERS = (PAYER, "6217000000000017", "6217000000000025", "6217000000000033", "6217000000000041",
            "6217000000000058")
START = datetime(2026, 1, 2, 10, 0, 7)


def _busy(count=60):
    """A ledger in daily use: ``(time, counterparty, side, amount, balance, serial)``."""
    rows, balance = [], Decimal(20000)
    for number in range(count):
        movement = Decimal((-1) ** number * (37 + 13 * (number % 53)) + (5 if number % 4 == 0 else 0))
        balance += movement
        rows.append((START + number * timedelta(hours=5, seconds=7), COUNTERS[number % len(COUNTERS)],
                     "贷" if movement > 0 else "借", abs(movement), balance, f"SYN-L-{20301001 + 7919 * number}"))
    return rows


def _total(rows, times=1):
    """The money of ``times`` copies of ``rows``, as the totals state it."""
    return f"{times * sum(row[3] for row in rows):.2f}"


HEAD = ["交易时间", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "币种", "交易流水号", "摘要", "IP地址", "商户名称"]


def _rows(rows, *, still=False, form="%Y-%m-%d %H:%M:%S", currency="CNY"):
    """The cells of ``_busy`` rows but the own number; ``still``: the balance column holds one value."""
    return [[f"{stamp:{form}}", None, "李四", counter, "张三", side, f"{amount:.2f}", "0.00" if still else f"{balance:.2f}",
             currency, serial, "转账", f"10.0.0.{number % 9}", "合成商店"] for number, (stamp, counter, side, amount, balance, serial) in enumerate(rows)]


def _table(name, books, *, turned=False):
    """One table of ``(own number, rows)``: a book below the other, or their rows ``turned`` about."""
    listed = [[[own if name == "本方账号" else cell for name, cell in zip(HEAD, row)] for row in rows] for own, rows in books]
    lines = sorted((row for rows in listed for row in rows), key=lambda row: row[0]) if turned else [row for rows in listed for row in rows]
    return name, ("\n".join(",".join(row) for row in [HEAD, *lines]) + "\n").encode()


FORMS = "%Y%m%d%H%M%S", "%Y-%m-%d %H:%M:%S"
NOTED = 1, 3, 5, 15, 17, 19


def _statement(count=44):
    """Three days of a receipt and a smaller payment without a clock, one day that returns to its balance, then a
    ledger in daily use. The payments of ``NOTED`` bear no number."""
    movements = [(day, Decimal(sign)) for day in range(3) for sign in (900 + day, -100 - day)]
    movements += [(5, Decimal(amount)) for amount in (-120, 120)]
    movements = [(datetime(2025, 12, 20) + timedelta(days=day), amount) for day, amount in movements]
    movements += [(stamp, amount if side == "贷" else -amount) for stamp, _, side, amount, *_ in _busy(count - len(movements))]
    rows, balance = [], Decimal(20000)
    for i, (stamp, amount) in enumerate(movements):
        balance += amount
        rows.append((stamp, COUNTERS[i % len(COUNTERS)], "贷" if amount > 0 else "借", abs(amount), balance,
                     "" if i in NOTED else f"SYN-R-{71003 + 7919 * i}"))
    return rows


def _export(name, rows, form=FORMS[1], note=None, owns=(ACCOUNT, THIRD), blank=""):
    cells = _rows(rows, form=form)
    for i in NOTED:
        if note and i < len(cells):
            cells[i][10] = note
    for line in cells:
        line[9] = line[9] or blank
    return _table(name, [(own, cells) for own in owns])


def _exports(rows, blank=""):
    return [_export("a.csv", rows, FORMS[0], "代付", blank=blank), _export("b.csv", rows, blank=blank),
            _export("c.csv", rows, note="汇兑", blank=blank)]


def extended():
    return [(*row[:-1], f"SYN-R-{7100300017 + 77919011 * i}" if row[-1] else "")
            for i, row in enumerate(_statement())]
