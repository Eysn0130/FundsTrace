"""A posting default or a projected card cannot eliminate another possible movement."""
import io

import openpyxl
import pytest

from test_cross_source_support import funds, register, withdraw
from test_mirror_closed_side_rule import _reopen
from test_mirror_posted_card_claims import CARD, SPLIT
from test_mirror_second_review import HEAD, book
from test_proven_destinations import A, B, C, D, E, NAMES, graph, imported, mixed_statement, rows_by, statement, trace
from test_trace_direction_contradicted import _book
from test_trace_route_split_block import _FORCED
from test_trace_unposted_competition import _gap, _main, _matched, _step


def _export(client, cid):
    response = client.get("/api/export/tracked.xlsx", params={"case_id": cid, "canvas_id": 0})
    workbook = openpyxl.load_workbook(io.BytesIO(response.raise_for_status().content), read_only=True)
    try:
        header, *rows = workbook["追踪流水"].values
        return sorted(row[header.index("流水ID")] for row in rows)
    finally:
        workbook.close()


def _pending(client, database, cid, anchor, direction):
    for cold in (False, True):
        if cold:
            _reopen(database)
        view = graph(client, cid)
        assert not view["trace_stale"] and view["tracked_ids"] == [int(anchor)]
        assert view["trace_pending"] == [{"anchor_id": anchor, "direction": direction, "reason": "order_unknown"}]
        assert _step(client, cid, anchor) == {"direction": direction, "status": "pending", "rule": "order_unknown"}
    client.post("/api/track/refresh", json={"case_id": cid}).raise_for_status()
    assert trace(client, cid, anchor, direction, x=1)["picked_ids"] == []
    assert _export(client, cid) == [anchor]


def _claim(client, cid, owner=A, *, spelling=None):
    day = ["2026-08-19 08:00:00", spelling or owner, NAMES[owner], C, NAMES[C], "借", "1.00", "0.00", "CNY",
           "SYN-CLAIM", "转账", "", CARD]
    return register(client, cid, book("claim.csv", [day], head=[*HEAD, "本方卡号"]))


def _other(client, cid, *, cards=("", CARD), currency="CNY", status="1"):
    # A net-zero pair on E's book need not appear in A's balances. Neither endpoint names A.
    rows = [[*_gap(f"09:2{i}:11", sign, owner=E, peer=C, currency=currency, status=status), *cards]
            for i, sign in enumerate(("贷", "借"))]
    rows.append([*_gap("16:12:34", "借", owner=B, peer=C, amount="7.00"), "", ""])
    head = [*HEAD, "交易日期时间", "交易是否成功", "对方卡号", "交易对方卡号"]
    batch = register(client, cid, book("other.csv", rows, head=head))
    for n in (2, 3):
        assert batch["rows"][n]["disposition"] == ("imported" if status == "1" else "unresolved")
    return batch


@pytest.mark.parametrize("direction,claim_first", [("target", True), ("source", False)])
def test_second_card_reopens_a_step_in_either_import_order(client, make_case, database, direction, claim_first):
    cid = make_case()
    credit, debit = _matched(client, cid)
    anchor, chosen = (credit, debit) if direction == "target" else (debit, credit)
    first, last = (_claim, _other) if claim_first else (_other, _claim)
    first(client, cid)
    assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
    original = _step(client, cid, anchor)
    assert original["proof"]["certain"] == "50.00"
    batch = last(client, cid)
    _pending(client, database, cid, anchor, direction)
    assert withdraw(client, cid, batch) == 200
    _reopen(database)
    assert _step(client, cid, anchor) == original
    assert _export(client, cid) == sorted([anchor, chosen])


@pytest.mark.parametrize("direction,missing", [
    ("target", "进"), ("source", "出"), ("target", "出"), ("source", "进"), ("target", None)])
def test_default_posting_cannot_exclude_a_foreign_rival(client, make_case, database, direction, missing):
    cid = make_case()
    own = mixed_statement(A, ("2026-05-19 09:00:00", B, "进", "50.00", "" if missing == "进" else "CNY"),
                          ("2026-05-19 10:00:00", D, "出", "50.00", "" if missing == "出" else "CNY"))
    imported(client, cid, own, "own.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    anchor, chosen = (credit, debit) if direction == "target" else (debit, credit)
    assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
    before = _step(client, cid, anchor)
    assert before["proof"]["score"] == 95
    # A defaulted receipt could instead pay USD. A defaulted debit could instead consume USD.
    side = "进" if missing == "出" else "出"
    rival = mixed_statement(A, ("2026-05-19 09:30:00", E, side, "50.00", "USD"))
    batch = imported(client, cid, rival, "usd.csv")["result"]
    if missing:
        _pending(client, database, cid, anchor, direction)
    else:
        assert trace(client, cid, anchor, direction)["picked_ids"] == [chosen]
        assert _step(client, cid, anchor) == before
    assert withdraw(client, cid, batch) == 200
    assert _step(client, cid, anchor) == before
    assert _export(client, cid) == sorted([anchor, chosen])


def test_shared_card_only_recalls_the_actual_row_in_the_possible_currency(client, make_case):
    cid = make_case()
    credit, debit = _matched(client, cid)
    # E shares the card, but E's other entries do not belong to A's ledger.
    for owner in (A, E):
        _claim(client, cid, owner)
    assert trace(client, cid, debit, "source")["picked_ids"] == [credit]
    original = _step(client, cid, debit)
    assert original["proof"]["certain"] == "50.00"
    for cards, unit, status, competes in [
            (("", ""), "CNY", "1", False), (("", CARD), "USD", "1", False),
            ((CARD, ""), "CNY", "1", True), (("", SPLIT), "CNY", "02", True), (("", SPLIT), "CNY", "1", True)]:
        batch = _other(client, cid, cards=cards, currency=unit, status=status)
        view = graph(client, cid)
        if competes:
            assert view["tracked_ids"] == [int(debit)]
            assert _step(client, cid, debit)["status"] == "pending"
        else:
            assert set(view["tracked_ids"]) == {int(credit), int(debit)}
            assert _step(client, cid, debit) == original
        assert withdraw(client, cid, batch) == 200
        assert _step(client, cid, debit) == original


@pytest.mark.parametrize("direction,status", [("target", "1"), ("source", "02")])
def test_missing_column_keeps_the_booking_but_not_an_ambiguous_sum(client, make_case, database, direction, status):
    cid = make_case()
    if direction == "target":
        moves = [("09:00:00", B, "进", "50.00"), ("10:00:00", C, "出", "20.00"), ("11:00:00", D, "出", "30.00")]
    else:
        moves = [("08:00:00", B, "进", "20.00"), ("09:00:00", C, "进", "30.00"), ("10:00:00", D, "出", "50.00")]
    data = statement(A, *(("2026-05-19 " + t, peer, side, value) for t, peer, side, value in moves))
    raw = data.replace("交易币种,".encode(), b"").replace(b",CNY,", b",")
    own = register(client, cid, ("no-unit.csv", raw))
    assert funds(client, cid) == (3, [{"currency": "CNY", "amount": "100.00"}])
    _main(client, cid)
    _claim(client, cid)
    ids = [str(own["rows"][i]["flow_id"]) for i in (2, 3, 4)]
    anchor = ids[0 if direction == "target" else -1]
    detail = trace(client, cid, anchor, direction)
    assert detail["decision"]["rule"] == "exact_sum" and set(detail["picked_ids"]) == set(ids) - {anchor}
    batch = _other(client, cid, currency="USD", status=status)
    _pending(client, database, cid, anchor, direction)
    assert withdraw(client, cid, batch) == 200
    assert _export(client, cid) == sorted(ids)


def test_a_balance_route_checks_past_the_last_visible_payment(client, make_case, database):
    cid = make_case()
    data = _book(*_FORCED, ("12:00:00", E, "进", "1.00", "51.00")).replace(b",CNY,", b",USD,")
    imported(client, cid, data, "verified.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    anchor = ids[B, A, "100.03"]
    assert trace(client, cid, anchor)["picked_ids"] == [ids[A, C, "20.01"], ids[A, D, "30.02"]]
    original = _step(client, cid, anchor)
    assert original["rule"] == "verified_balance_route" and original["proof"]["certain"] == "50.03"
    # Before the next credit, another debit might use the remaining 50.00.
    for unit in ("CNY", ""):
        other = mixed_statement(A, ("2026-05-19 11:30:00", E, "出", "50.00", unit))
        batch = imported(client, cid, other, "later.csv")["result"]
        _reopen(database)
        if unit:
            assert _step(client, cid, anchor) == original
        else:
            assert graph(client, cid)["tracked_ids"] == [int(anchor)]
            assert "proof" not in _step(client, cid, anchor)
            assert not trace(client, cid, anchor)["picked_ids"]
        assert withdraw(client, cid, batch) == 200
        assert _step(client, cid, anchor) == original


def test_changed_card_reaches_the_ledger_despite_its_original_spelling(client, make_case, database):
    cid = make_case()
    credit, debit = _matched(client, cid)
    _claim(client, cid, spelling=A[:4] + "-" + A[4:])
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    batch = _other(client, cid)
    _pending(client, database, cid, credit, "target")
    assert withdraw(client, cid, batch) == 200
    assert _export(client, cid) == sorted([credit, debit])


@pytest.mark.parametrize("unit", ["CNY", ""])
def test_an_offset_rival_needs_a_possible_currency_and_clock(client, make_case, unit):
    cid = make_case()
    data = mixed_statement(A, ("2026-05-19 08:00:00", E, "出", "1.00"),
                           ("2026-05-19 09:00:00", B, "进", "50.00", unit),
                           ("2026-05-19 10:00:00", D, "出", "50.00"),
                           ("2026-05-19 11:00:00", C, "进", "1.00"))
    imported(client, cid, data, "local.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    assert trace(client, cid, credit)["picked_ids"] == [debit]
    # 23:30 UTC can be no earlier than 11:30 locally. 21:30 UTC can be
    # 09:30 locally, inside the step. Both are on the same written date.
    for clock in ("23:30", "21:30"):
        other = mixed_statement(A, (f"2026-05-19 {clock}:00+00:00", E, "出", "50.00", "USD"))
        batch = imported(client, cid, other, f"utc-{clock[:2]}.csv")["result"]
        competes = not unit and clock == "21:30"
        assert set(graph(client, cid)["tracked_ids"]) == ({int(credit)} if competes else {int(credit), int(debit)})
        assert trace(client, cid, credit)["picked_ids"] == ([] if competes else [debit])
        assert withdraw(client, cid, batch) == 200


def test_another_currency_can_still_interrupt_a_continuous_sum_across_zones(client, make_case):
    cid = make_case()
    data = mixed_statement(A, ("2026-05-19 09:00:00", B, "进", "50.00"),
                           ("2026-05-19 10:00:00", C, "出", "20.00"),
                           ("2026-05-19 11:00:00", D, "出", "30.00"),
                           ("2026-05-19 22:30:00+00:00", E, "出", "5.00", "USD"))
    imported(client, cid, data, "run.csv")
    _main(client, cid)
    # 22:30 UTC can be 10:30 locally, between the two debits.
    detail = trace(client, cid, rows_by(client, cid)[B, A, "50.00"])
    assert not detail["picked_ids"] and detail["decision"]["status"] == "pending"


def test_foreign_book_arriving_first_also_blocks_automatic_drawing(client, make_case, database):
    cid = make_case()
    usd = mixed_statement(A, ("2026-05-19 09:30:00", E, "出", "50.00", "USD"))
    rival = imported(client, cid, usd, "earlier-import.csv")["result"]
    local = mixed_statement(A, ("2026-05-19 09:00:00", B, "进", "50.00", ""),
                            ("2026-05-19 10:00:00", D, "出", "50.00"))
    imported(client, cid, local, "local.csv")
    _main(client, cid)
    ids = rows_by(client, cid)
    credit, debit = ids[B, A, "50.00"], ids[A, D, "50.00"]
    client.post("/api/track", json={"case_id": cid, "flow_ids": [int(credit)]}).raise_for_status()
    client.post("/api/main-accounts", json={"case_id": cid, "account": D}).raise_for_status()
    _reopen(database)
    view = graph(client, cid)
    assert view["tracked_ids"] == [int(credit)]
    assert view["trace_pending"] == [{"anchor_id": credit, "direction": "target", "reason": "order_unknown"}]
    assert _step(client, cid, credit)["origin"] == "auto"
    assert withdraw(client, cid, rival) == 200
    assert _export(client, cid) == sorted([credit, debit])
