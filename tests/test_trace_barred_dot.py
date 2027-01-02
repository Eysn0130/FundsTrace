"""An automatic step that another ledger's records keep from being proven shows its dot (v21).

An automatic step between main accounts draws only what is proven. When it is not proven because
another ledger books money of the account that its own ledger does not show, the inflow keeps a dot
wherever it is on the canvas (here drawn by the step before it), instead of nothing.
"""
from decimal import Decimal

from test_proven_destinations import A, B, C, E, NAMES, graph, imported, rows_by

HEADER = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,余额,交易币种,摘要"


def statement(own, *rows, opening="1000.00"):
    """A statement whose balance chain closes, so that the two sides of a transfer fold (W5)."""
    lines, balance = [HEADER], Decimal(opening)
    for clock, counter, direction, amount in rows:
        balance += Decimal(amount) if direction == "进" else -Decimal(amount)
        lines.append(",".join([clock, own, NAMES[own], counter, NAMES.get(counter, ""), direction, amount,
                               str(balance), "CNY", "转账"]))
    return ("\n".join(lines) + "\n").encode()


def canvas(client, cid):
    value = graph(client, cid)
    return ({int(flow) for flow in value["tracked_ids"]},
            {(int(item["anchor_id"]), item["reason"]) for item in value["trace_pending"]})


def test_an_automatic_step_barred_by_another_ledger_keeps_its_dot(client, make_case):
    cid = make_case("SYN barred automatic step")
    imported(client, cid, statement(C, ("2026-06-01 08:00:00", E, "进", "1.00")), "c.csv", mark_own=True)
    imported(client, cid, statement(A, ("2026-06-16 08:00:00", E, "出", "5.00"), ("2026-06-17 08:00:00", E, "进", "100.00"),
                                    ("2026-06-17 08:30:00", B, "出", "100.00"), ("2026-06-18 08:00:00", E, "进", "5.00"), opening="5.00"),
             "a.csv", mark_own=True)
    imported(client, cid, statement(B, ("2026-06-16 08:00:00", E, "出", "5.00"), ("2026-06-17 08:30:30", A, "进", "100.00"),
                                    ("2026-06-17 10:00:00", C, "出", "100.00"), ("2026-06-18 08:00:00", E, "进", "5.00"), opening="5.00"),
             "b.csv", mark_own=True)
    rows = {key: int(value) for key, value in rows_by(client, cid).items()}
    to_c = rows[(B, C, "100.00")]
    drawn, dots = canvas(client, cid)
    assert to_c in drawn and dots == set()
    to_b = next(flow for flow in drawn if flow != to_c and flow != rows[(E, A, "100.00")])

    # 戊's ledger books money paid to 乙 at 09:30 that 乙's own ledger does not show.
    imported(client, cid, statement(E, ("2026-06-17 09:30:00", B, "出", "30.00")), "e.csv")
    drawn, dots = canvas(client, cid)
    assert to_c not in drawn and to_b in drawn
    assert (to_b, "order_unknown") in dots
