"""Random ledgers with columns beside the payment: the rule takes the column that moved the money, or none.

Half of the balances run on by units (or by a principal), with the money in another column or nowhere. The first form of
the rule read 2,667 of 26,809 such tables by the units (2026-12-29); the seed keeps this run the same."""
import random
from collections import Counter
from decimal import Decimal

from app import table_import, table_structure_reading

NAMES = ["资金金额", "本次划转", "确认资金", "交易确认额", "往来款", "结转额", "单笔金", "转付额", "计价额", "成交金", "核定款", "清算额", "划款", "付款额外", "合计额"]
CENT = Decimal("0.01")


def _table(chance):
    """(whether the balance is money, the kind of each column, the rows, their figures) of one made-up ledger."""
    money, whole = chance.random() < 0.5, chance.random() < 0.3
    balance, total, rows = Decimal(chance.randint(0, 9_000_000)) / 100, Decimal(0), []
    for _ in range(chance.randint(6, 24)):
        moved = Decimal(chance.randint(1, 60)) if whole else Decimal(chance.randint(1, 900_000)) / 100
        price = Decimal(chance.choice(["1", "1", "1.371", "2", "0.998"]))
        paid = moved if money else (moved * price).quantize(CENT)
        fee = Decimal(chance.choice([0, 0, 0, 50, 350, 1200])) / 100
        balance, total = balance + chance.choice([1, -1]) * moved, total + paid
        rows.append({"moved": moved, "paid": paid, "price": price, "fee": fee, "gross": paid + fee, "near": paid + (chance.random() < 0.2),
                     "total": total, "balance": balance})
    kinds = ["moved", *chance.sample(["paid", "price", "fee", "gross", "near", "total"], chance.randint(0, 4))]
    chance.shuffle(kinds)
    if chance.random() < 0.4:
        rows.reverse()
    if chance.random() < 0.15:
        chance.choice(rows)["balance"] += CENT
    if chance.random() < 0.15:
        rows.pop(chance.randrange(len(rows)))
    return money, kinds, rows


def test_no_random_ledger_is_read_by_another_column():
    chance, seen = random.Random(20261229), Counter()
    profile = table_import.PROFILE
    with table_structure_reading.reading(True):
        for _ in range(3000):
            money, kinds, rows = _table(chance)
            names = dict(zip(kinds, chance.sample(NAMES, len(kinds))))
            names.update({kind: name for kind, name in (("price", "单价"), ("fee", "手续费")) if kind in names and chance.random() < 0.7})
            header = ["发生日期", *(names[kind] for kind in kinds), "账面余额", "说明"]
            body = [[f"2025-03-{at + 1:02d}", *(format(row[kind], "f") for kind in kinds), format(row["balance"], "f"), "划转"] for at, row in enumerate(rows)]
            page = [["虚构信托公司 资金明细"], ["户名：合成甲"], header, *body]
            found = table_import._candidates(header, profile, region_rows=(page, 3)).get("amount")
            if not found:
                seen["waits"] += 1
                continue
            column = kinds[found[0]["index"] - 1]
            if not money and "paid" not in kinds:
                seen["units alone"] += 1  # Nothing on the page says that these are units: no reader could tell.
                continue
            # With units at a price of one in every row, units and money are the same figures.
            assert [row[column] for row in rows] == [row["moved"] for row in rows], (money, column, header, body)
            seen["read"] += 1
    assert seen["read"] >= 150 and seen["waits"] >= 1500, seen
