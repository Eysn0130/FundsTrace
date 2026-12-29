"""Registered two-table Alipay lifecycle. Synthetic book and original orders only."""
from datetime import datetime, timedelta
from decimal import Decimal
import os

from app.services import wallet_links
from test_counterparty_terminals import edge_money, graph
from test_cross_source_support import cold_reopen, funds, register, withdraw
from test_registered_question_scale import _timing
from test_wallet_statement import ALI_BOOK, ALI_ORDERS, CLOCK, LEDGER, PAYMENT, csv_file


def _books(n):
    at = datetime.fromisoformat(CLOCK)
    opening = LEDGER[0][:]
    opening[5] = opening[7] = "100000.00"
    ledger, orders = [ALI_BOOK, opening], [ALI_ORDERS]
    for i in range(n):
        balance, order = LEDGER[1][:], PAYMENT[:]
        stamp = at + timedelta(seconds=i)
        balance[0] = order[0] = f"4200000000{i:020d}"
        balance[4] = f"{stamp:%Y-%m-%d %H:%M:%S}.345000"
        balance[7] = format(Decimal(10_000_000 - 357 * (i + 1)).scaleb(-2), ".2f")
        order[1], order[14] = f"45{i:015d}", f"19{i:015d}"
        order[3] = f"{stamp:%Y-%m-%d %H:%M:%S}"
        order[4] = f"{stamp + timedelta(seconds=5):%Y-%m-%d %H:%M:%S}"
        ledger.append(balance)
        orders.append(order)
    # Reverse the export's physical order. Only the stated clocks are authoritative.
    return csv_file(ledger, "gb18030"), csv_file([orders[0], *reversed(orders[1:])], "gb18030")


def test_each_order_has_one_leg_and_its_withdrawal_keeps_every_balance(client, database, make_case):
    n = int(os.environ.get("FT_BENCH_ALIPAY_PAYMENTS", "8"))
    assert 2 <= n <= 20_000
    print("synthetic Alipay observations", 2 * n + 1, flush=True)
    case = make_case("SYN balanced institutional originals")
    ledger, orders = _books(n)
    with _timing("register_ledger"):
        book = register(client, case, ("book.csv", ledger), timeout=30 if n == 8 else 7200)
    total = format(Decimal(10_000_000 + 357 * n).scaleb(-2), ".2f")
    expected = [{"currency": "CNY", "amount": total}]
    assert funds(client, case) == (n + 1, expected)
    with _timing("register_orders"):
        order = register(client, case, ("orders.csv", orders), timeout=30 if n == 8 else 7200)
    cold_reopen(database)
    with _timing("cold_stats"):
        assert funds(client, case) == (2 * n + 1, expected)
    with _timing("order_proofs"):
        proved, pending, original = wallet_links.ledger_pairs(case)
    assert len(proved) == n and not pending and len(original) == 2 * n
    # The nth order is first in its file. No two receipts may claim the same observation.
    pairs = set()
    for left, right in proved:
        a, b = (original[item][0] for item in (left, right))
        if a["source_id"] != book["source_id"]:
            a, b = b, a
        assert (a["source_id"], b["source_id"]) == (book["source_id"], order["source_id"])
        pairs.add((a["source_row"], b["source_row"]))
    assert pairs == {(i + 3, n + 1 - i) for i in range(n)}
    marked = [flow_id for flow_id, (row,) in original.items()
              if row["source_row"] in ((3, 4) if row["source_id"] == book["source_id"] else (n, n + 1))]
    assert len(marked) == 4
    assert client.post("/api/track", json={"case_id": case, "flow_ids": marked}).is_success
    canvas = graph(client, case)
    assert canvas["transaction_count"] == 2
    assert sum(map(edge_money, canvas["edges"])) == Decimal("7.14")
    with _timing("withdraw_orders"):
        assert withdraw(client, case, order) == 200
    cold_reopen(database)
    assert funds(client, case) == (n + 1, expected)
    assert wallet_links.ledger_pairs(case) == (set(), set(), {})
    remaining = graph(client, case)
    assert remaining["transaction_count"] == 2
    assert sum(map(edge_money, remaining["edges"])) == Decimal("7.14")
    with _timing("withdraw_ledger"):
        assert withdraw(client, case, book) == 200
    assert funds(client, case) == (0, []) and not graph(client, case)["edges"]
